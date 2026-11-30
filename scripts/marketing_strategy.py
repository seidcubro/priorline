"""What the marketing record says to do next, and what it does not say yet.

marketing_intel.py keeps the record. This reads it: which version of a video
to make next, what to write under it, what is known and how well, whether an
experiment has shown anything, and the weekly report and the private dashboard.

    python scripts/marketing_strategy.py plan FORMAT          what the next video would be given
    python scripts/marketing_strategy.py experiments          each one, read at the same age
    python scripts/marketing_strategy.py decide VARIABLE ARM --why "..."
    python scripts/marketing_strategy.py rollback             undo the last decision
    python scripts/marketing_strategy.py learn list|add|move|import|export ...
    python scripts/marketing_strategy.py research             the standing questions
    python scripts/marketing_strategy.py report               the weekly read
    python scripts/marketing_strategy.py dashboard            marketing/reports/dashboard.html

Three rules hold everything here together.

An idea is never written down as a result. Everything known sits in one of six
drawers (external, hypothesis, preliminary, validated, rejected, retired) and
only a closed experiment or a decision of mine moves it.

Two posts are compared at the same age, inside the same format, and never on
fewer than MIN_ARM posts and MIN_REACH people an arm. Passing that bar earns an
interval, not a verdict: the interval is what gets read.

None of it touches the prediction models. This file reads the public record to
quote it and nothing else.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import random
import re
import statistics
import sys
import urllib.request
from pathlib import Path

import marketing_intel as intel

ROOT = intel.ROOT
CACHE = intel.CACHE
REPORTS = intel.REPORTS
KNOWLEDGE = intel.HOME / "knowledge.md"
API = "https://api.priorline.io/api/v1"
MIN_ARM = 8          # posts an arm before anything is compared
MIN_REACH = 300      # people reached an arm, in total, before anything is compared
AGE = 24             # hours old at which posts are compared
LATE = 48            # a day-old reading taken later than this is left out
BANDIT_AT = 30       # posts an arm before adaptive selection is worth building
CATEGORIES = ("validated", "preliminary", "hypothesis", "external", "rejected", "retired")
AREAS = ("hooks", "retention", "players", "markets", "timing", "formats", "visuals", "audio",
         "captions", "competitors", "conversions", "branding", "economics", "method")

# What is being tried. Arms are listed with today's way first.
EXPERIMENTS = [
    {"variable": "hook", "arms": ["player first", "number first"], "formats": ["pick"],
     "metric": "watched",
     "hypothesis": "A pick video that opens on its most telling number holds more of its "
                   "viewers than one that opens on the player's name and the line."},
    {"variable": "reveal", "arms": ["pick last", "pick first"], "formats": ["pick"],
     "metric": "watched",
     "hypothesis": "Saying the pick in the first sentence and then arguing it holds viewers "
                   "better than building to it at the end."},
    {"variable": "length", "arms": ["full", "short"], "formats": ["pick"],
     "metric": "watched",
     "hypothesis": "A cut of about 30 seconds is watched through more often than one of "
                   "about 55 and loses nothing in interactions per person reached."},
    {"variable": "caption", "arms": ["short", "detail", "question"], "formats": None,
     "metric": "engaged",
     "hypothesis": "A short caption or one that opens on a question draws more likes, "
                   "comments, shares and saves per person reached than the full breakdown."},
    {"variable": "cta", "arms": ["record", "board"], "formats": None,
     "metric": "engaged",
     "hypothesis": "Pointing at the full board for the game sends more people on than "
                   "pointing at the graded record."},
    {"variable": "format", "arms": ["pick", "called", "miss", "receipt", "best"],
     "formats": None,
     "metric": "watched", "status": "watching",
     "hypothesis": "Receipts and called-it reels are watched longer and shared more than "
                   "pick reels. Not assigned: the games decide which of these can be made."},
]
DEFAULTS = {"hook": "player first", "reveal": "pick last", "length": "full",
            "caption": "short", "cta": "record"}
# One at a time, in this order. A reel reaches about fifteen people, so five
# things changing at once would take years to tell apart and would tangle with
# each other long before that. The next one opens when the one before it is
# decided. Format is watched alongside and never assigned.
ORDER = ["hook", "length", "reveal", "caption", "cta"]
CTA = {"record": "Every pick is graded in public, win or lose. The whole record is at "
                 "priorline.io (link in bio).",
       "board": "The full board, with the numbers under every pick, is at priorline.io "
                "(link in bio)."}
# What each area keeps asking. The weekly research pass answers these from
# public pages and writes what it finds into the external drawer.
QUESTIONS = {
    "hooks": "What do the first three seconds of the most-watched short sports analytics "
             "videos have in common?",
    "retention": "What is published about why viewers leave short videos, and at what point?",
    "formats": "Which formats (results, predictions, explainers, trends) do sports data "
               "accounts post most, and which draw the most public engagement?",
    "captions": "What is published about caption length, questions and hashtags on Reels?",
    "timing": "When do NFL and fantasy audiences engage with short video across the week?",
    "competitors": "What are the larger prop, fantasy and analytics accounts doing that "
                   "PriorLine is not, and what do they claim that PriorLine will not?",
    "conversions": "What is published about turning short-video viewers into site visitors?",
    "branding": "How do accounts that publish their losses present them?",
    "visuals": "Which chart and on-screen text conventions read best on a phone?",
    "audio": "What is published about voice-over and music on retention?",
}


# ------------------------------------------------------------------- setup

def seed(con):
    """The experiments and today's defaults, once. Cheap enough to run on
    every open."""
    have = {r["variable"]: r for r in con.execute("SELECT * FROM experiments")}
    for e in EXPERIMENTS:
        row = have.get(e["variable"])
        vals = (json.dumps(e["arms"]), e["hypothesis"], e["metric"],
                json.dumps(e["formats"]) if e["formats"] else None)
        if row is None:
            con.execute("INSERT INTO experiments (opened, variable, arms, hypothesis, metric, "
                        "formats, measure, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (intel.stamp(), e["variable"], *vals, e["metric"],
                         e.get("status", "open")))
        elif row["metric"] is None or (row["arms"] != vals[0] and row["status"] != "closed"
                                       and e["variable"] in ("format", "caption")):
            # A row from before experiments were assigned and measured.
            # The list of versions is brought up to date; where the experiment
            # stands in the line is left as it is.
            con.execute("UPDATE experiments SET arms = ?, hypothesis = ?, metric = ?, "
                        "formats = ?, measure = ?, status = ? WHERE id = ?",
                        (*vals, e["metric"], e.get("status") or (
                            row["status"] if row["metric"] is not None else "open"), row["id"]))
    set_ = {r["variable"] for r in con.execute("SELECT variable FROM defaults")}
    for variable, arm in DEFAULTS.items():
        if variable not in set_:
            con.execute("INSERT OR IGNORE INTO defaults (variable, arm, since) VALUES (?, ?, ?)",
                        (variable, arm, intel.stamp()))
    # Looked for before it is written: opening the record must not take the
    # write lock when there is nothing to do (see marketing_intel.db).
    if not intel.noted(con, "experiments_one_at_a_time"):
        # Until 29 November 2026 all five were open at once.
        for v in ORDER:
            con.execute("UPDATE experiments SET status = ? WHERE variable = ? AND "
                        "status IN ('open', 'queued')", ("open" if v == ORDER[0] else "queued", v))
        con.execute("UPDATE defaults SET arm = 'short', since = ? WHERE variable = 'caption' "
                    "AND arm = 'detail'", (intel.stamp(),))
        con.execute("INSERT INTO decisions (at, variable, old, new, reason, evidence) VALUES "
                    "(?, 'caption', 'detail', 'short', ?, ?)",
                    (intel.stamp(), "By instruction, not by experiment: a caption is not the "
                     "script written out, and the caption experiment is queued behind three "
                     "others.", "One outside analysis found reels with captions over 500 "
                     "characters reached fewer people (low confidence)."))
        # Videos not yet posted go back to today's way for the queued things.
        for a in con.execute("SELECT id, arms FROM assets WHERE reel_id IS NULL").fetchall():
            arms = json.loads(a["arms"] or "{}")
            if arms:
                arms.update({v: (DEFAULTS[v] if v != "caption" else "short")
                             for v in ("caption", "cta") if v in arms})
                con.execute("UPDATE assets SET arms = ? WHERE id = ?", (json.dumps(arms), a["id"]))
        intel.note(con, "experiments_one_at_a_time", intel.stamp())
    if con.execute("SELECT 1 FROM findings WHERE category IS NULL LIMIT 1").fetchone():
        con.execute("UPDATE findings SET category = 'validated', area = 'method' "
                    "WHERE category IS NULL AND kind = 'rule'")
        con.execute("UPDATE findings SET category = 'hypothesis' WHERE category IS NULL")
    con.commit()


def version(con):
    """Which strategy a video was made under: one more for every decision."""
    return 1 + con.execute("SELECT COUNT(*) c FROM decisions WHERE undone IS NULL").fetchone()["c"]


# -------------------------------------------------------------- assignment

def applies(e, fmt):
    fmts = json.loads(e["formats"]) if e["formats"] else None
    return fmts is None or fmt in fmts


def assign(con, fmt, only=None, asset=None):
    """The arm of each variable the next video of this format gets.

    While an experiment is open the arms are kept within one post of each
    other, and inside that the choice is random and separate for each
    variable, so two variables do not end up always changing together. Once
    one is decided, everything gets the decided arm.
    """
    out = {}
    made = [json.loads(a["arms"] or "{}") for a in con.execute(
        "SELECT arms FROM assets WHERE format = ? AND id != ?", (fmt, asset or ""))]
    defaults = {r["variable"]: r["arm"] for r in con.execute("SELECT * FROM defaults")}
    for e in con.execute("SELECT * FROM experiments ORDER BY id").fetchall():
        v = e["variable"]
        if v not in DEFAULTS or not applies(e, fmt) or (only and v not in only):
            continue
        if e["status"] != "open":
            out[v] = defaults.get(v, DEFAULTS[v])
            continue
        arms = json.loads(e["arms"])
        counts = {a: sum(1 for m in made if m.get(v) == a) for a in arms}
        low = min(counts.values())
        open_to = [a for a in arms if counts[a] <= low] if max(counts.values()) - low >= 1 else arms
        seed_ = hashlib.sha1(f"{v}|{fmt}|{sum(counts.values())}|{asset or ''}".encode()).hexdigest()
        out[v] = random.Random(seed_).choice(open_to)
    return out


def plan(fmt, force=None):
    """Everything the builder should know before it makes a video: the arms,
    why each was chosen, and what is known that bears on this format."""
    if intel.server() and not force:
        try:
            return intel.remote("GET", f"plan?format={fmt}")
        except Exception as err:   # noqa: BLE001
            print(f"  the server could not be asked ({err}); choosing from the copy here")
    con = intel.db()
    arms = assign(con, fmt)
    why = {}
    for v, arm in arms.items():
        e = con.execute("SELECT * FROM experiments WHERE variable = ?", (v,)).fetchone()
        why[v] = ("experiment open, arms kept even" if e["status"] == "open"
                  else "waiting its turn, today's way" if e["status"] == "queued"
                  else "decided" if arm != DEFAULTS[v] else "today's way")
    for v, arm in (force or {}).items():
        arms[v], why[v] = arm, "set by hand"
    known = [dict(f) for f in con.execute(
        "SELECT id, category, area, statement FROM findings WHERE category IN "
        "('validated', 'preliminary') ORDER BY category DESC, id")]
    out = {"format": fmt, "arms": arms, "why": why, "version": version(con), "known": known}
    con.close()
    return out


def show_plan(p):
    print(f"  strategy {p['version']}: " + ", ".join(
        f"{v} = {a} ({p['why'][v]})" for v, a in p["arms"].items()))
    for f in p["known"][:4]:
        print(f"    {f['category']}: {f['statement'][:110]}")


# ---------------------------------------------------------------- captions

LEADS = ("First up. ", "Now, why. ", "Now check this out. ", "And here's the big one. ",
         "And the big one. ", "Start here. ", "And get this. ", "So here's the play. ",
         "So that's the play. ", "Here's why. ")
FILLER = (" Let's break it down.", " Over, or under?", " Here's both sides.",
          " Here's the receipt, and here's why.", " Here's why.", " Here they are.")
# The voice says we. Written down it is PriorLine or our model, never I: this
# is a company's account, not a tipster's.
OURS = [("We still like the", "PriorLine still has the"), ("we have the", "PriorLine has the"),
        ("We gave this one a", "Our model gave this one a"),
        ("picks we rate at", "picks our model rates at"),
        ("Our number", "Our model's number"), ("our number", "our model's number"),
        ("We took", "PriorLine took"), ("We posted", "PriorLine posted"),
        ("We had", "PriorLine had"), ("We got that one wrong", "PriorLine got that one wrong"),
        ("what we saw", "what our model saw"),
        ("we posted", "PriorLine posted"), ("the one we got wrong", "the one PriorLine got wrong"),
        ("We didn't see that coming", "Our model did not see that coming"),
        ("We show the losses too.", "The losses are shown too."),
        ("Our other elite picks", "PriorLine's other elite picks"),
        ("one of our elite picks", "one of PriorLine's elite picks"),
        ("our elite picks", "PriorLine's elite picks")]
ELITE = re.compile(r",?\s*(?:and\s+)?(?:(?:our|PriorLine's) elite picks|those|which)\s+"
                   r"(?:have been|are|is)\s+(?:right|correct)\s+[\d.]+ percent of the time"
                   r"(?: this season)?(?:, on \d+ picks)?"
                   r"(?:,? and their prices needed \d+(?:\.\d+)?)?", re.I)


def written(say):
    """A spoken line as it should read: no lead-in, no shouting."""
    say = re.sub(r"\s*Every pick,? graded in public.*$", "", say.strip(), flags=re.S)
    say = re.sub(r"\s*Graded in public at prior line.*$", "", say, flags=re.S)
    for lead in LEADS:
        if say.startswith(lead):
            say = say[len(lead):]
    for words in FILLER:
        say = say.replace(words, "")
    say = say.replace("!", ".").replace(" percent", "%")
    for old, new in OURS:
        say = say.replace(old, new)
    say = say.strip()
    return say[:1].upper() + say[1:]


def sentences(text):
    """Split on full stops that end a sentence, not the ones in C.J. or 3.5."""
    return [s for s in re.split(r"(?<=[^A-Z][.?!])\s+(?=[A-Z])", text.strip()) if s]


def kind_of(i, text):
    t = text.strip()
    if t.startswith("Didn't think"):
        return "called"
    if "elite picks" in t and "percent of the time" in t and i > 0:
        return "elite"
    if t.startswith("Straight up"):
        return "torn"
    if t.startswith(("The case against", "One thing against", "It wasn't all one way")):
        return "against"
    if t.startswith(("So here's the play", "So that's the play")):
        return "pick"
    if t.startswith(("Start here", "And get this", "And going in")):
        return "ten"
    if t.startswith("Our other elite picks"):
        return "rows"
    if "graded in public" in t.lower() and "dot I O" in t:
        return "end"
    if t.startswith(("And the one we got wrong", "Here's what happened")):
        return "miss"
    return "open" if i == 0 else "number"


def record(fresh=False):
    """This season's elite record under today's rules, as the site shows it.
    Read from the public API and kept for half a day."""
    f = CACHE / "replay.json"
    if intel.OFFLINE[0]:
        return None
    try:
        if not fresh and f.exists():
            kept = json.loads(f.read_text(encoding="utf-8"))
            if (intel.now() - dt.datetime.fromisoformat(kept["at"])).total_seconds() < 43200:
                return kept["elite"]
        req = urllib.request.Request(f"{API}/record/replay",
                                     headers={"User-Agent": "priorline-marketing"})
        with urllib.request.urlopen(req, timeout=30) as r:
            row = next(t for t in json.load(r)["tiers"] if t["tier"] == "elite")
        elite = {k: row[k] for k in ("hit", "picks", "needed", "lo", "hi")}
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"at": intel.stamp(), "elite": elite}), encoding="utf-8")
        return elite
    except Exception:   # noqa: BLE001
        return None


def elite_line(e):
    """The elite tier's record the only way it may be quoted: how often, on
    how many, against what its prices needed, and under which rules."""
    if not e:
        return "PriorLine's elite picks are graded in public, win or lose, at priorline.io."
    gap = 100 * (e["hit"] - e["needed"])
    where = ("level with" if abs(gap) < 0.05 else
             f"{abs(gap):.1f} points {'short of' if gap < 0 else 'ahead of'}")
    return (f"PriorLine's elite picks this season: {100 * e['hit']:.1f}% right on {e['picks']} "
            f"graded picks, tiered by the rule the board uses today and applied back over the "
            f"season. Their prices needed {100 * e['needed']:.1f}%, so the tier is {where} "
            "break-even. A hit rate is not a profit.")


def no_elite(text):
    return re.sub(r"\.\s*\.", ".", ELITE.sub("", text))


def tags(meta):
    out = []
    if meta.get("player") and meta.get("format") in ("pick", "called", "miss"):
        out.append("#" + re.sub(r"[^A-Za-z]", "", meta["player"]))
    teams = [re.sub(r"\W", "", t) for t in str(meta.get("game") or "").split(" at ")]
    if len(teams) == 2:
        out += ["#" + t for t in teams if t]
    return " ".join(dict.fromkeys(out + ["#NFLProps", "#PlayerProps"]))


def against_line(text):
    """One contrary number, without the sentence that waves it away."""
    s = [x for x in sentences(written(text))
         if not x.startswith(("PriorLine still has", "The case against", "It wasn't all one way",
                              "One thing against"))]
    return "The case against: " + " ".join(s[:2]) if s else None


def caption(meta, style=None, cta=None):
    """The caption to post under a video.

    Three shapes. `detail` is the whole argument, `short` is the call and the
    one number that carries it, `question` asks before it answers. Every shape
    keeps the number that argues against the pick: a caption is not let off
    the rule the video follows.
    """
    style = style or DEFAULTS["caption"]
    fmt = meta.get("format", "pick")
    raw = [p.strip() for p in (meta.get("parts") or [meta["script"]]) if p and p.strip()]
    kinds = [(kind_of(i, p), p) for i, p in enumerate(raw)]
    get = lambda k: [p for kk, p in kinds if kk == k]   # noqa: E731
    elite = None
    if any(k == "elite" for k, _ in kinds) or ELITE.search(" ".join(raw)):
        elite = elite_line((meta.get("facts") or {}).get("elite") or record())
    numbers = [written(p) for p in get("number")]
    lead = (meta.get("facts") or {}).get("lead")
    if lead and numbers:
        # The video opened on this sentence, so the caption's first number
        # would be missing it.
        numbers[0] = written(lead) + " " + numbers[0]
    contra = get("against")
    body = []
    if fmt == "pick" and get("pick"):
        pick = get("pick")[0]
        call = re.search(r"\b([Oo]ver|[Uu]nder) (\d+(?:\.\d+)?) ([a-z ]+?)[!.]\s*$", pick)
        name = meta.get("player") or raw[0].split(",")[0]
        nums = re.search(r"number is (\d+(?:\.\d+)?),? (?:and )?the line is (\d+(?:\.\d+)?)", pick)
        model = (f"Our model's number is {nums.group(1)} against a line of {nums.group(2)}."
                 if nums else None)
        side, line, unit = (call.group(1).lower(), call.group(2), call.group(3)) if call \
            else (meta.get("side") or "", "", "")
        head = f"{name} {side} {line} {unit}.".replace("  ", " ")
        if style == "question":
            body = [f"{name}: over or under {line} {unit}?",
                    f"PriorLine has the {side}. " + (numbers[0] if numbers else "")]
        else:
            body = [head] + numbers[:1 if style == "short" else None]
        if style == "detail":
            body += [written(p) for p in get("torn") + get("ten")]
            body += [written(p) for p in contra]
        elif contra:
            body.append(against_line(contra[0]))
        body.append(model)
        if style == "question":
            body.append("Which side do you have?")
    elif fmt == "called" and get("called"):
        opened = written(get("called")[0])
        if style == "question":
            m = re.match(r"Didn't think (.+?) would (stay under|go over) (.+?)\? PriorLine did\.\s*(.*)",
                         opened)
            if m:
                opened = (f"Who had {m.group(1)} {'under' if 'under' in m.group(2) else 'over'} "
                          f"{m.group(3)}? PriorLine did. {m.group(4)}").strip()
        body = [opened]
        if elite:
            body.append("This was an elite pick. " + elite)
        if style == "detail":
            body += numbers + [written(p) for p in contra] + [written(p) for p in get("ten")]
            body += [written(p) for p in get("rows")]
        else:
            body += numbers[:1]
            if contra:
                body.append(against_line(contra[0]))
    else:
        said = [written(no_elite(p)) for k, p in kinds if k != "end"]
        if fmt in ("stat", "lesson", "product"):
            # Short already, and the sentence is the whole point of it.
            body = [s for s in said if s != "One number from this week."]
            if fmt == "stat":
                body.append("One number from this week's board. No pick attached.")
        elif style == "detail":
            body = said
        else:
            # The headline, and the miss if there was one. A receipt that
            # leaves out the loss is not a receipt.
            body = said[:1] + [written(p) for p in get("miss")]
            if style == "question":
                body.append("Did you have this one too?" if fmt == "miss"
                            else "Which one did you have?")
        if elite and fmt == "miss":
            body.append("This was an elite pick. " + elite)
        elif elite:
            body.insert(1, elite)
    body = [b for b in body if b and b.strip()]
    return "\n\n".join(body + [CTA.get(cta or DEFAULTS["cta"], CTA["record"]), intel.LEGAL,
                               tags(meta)])


# --------------------------------------------------------------- knowledge

def learn(con, statement, category, area, **f):
    """Put one thing in the knowledge base, or update it if it is there."""
    assert category in CATEGORIES, category
    row = con.execute("SELECT * FROM findings WHERE statement = ?", (statement,)).fetchone()
    fields = {k: f.get(k) for k in ("evidence", "confidence", "source", "url", "collected",
                                    "limitations", "relevance", "hypothesis", "applies")}
    if row:
        for k, v in {**fields, "category": category, "area": area}.items():
            if v is not None and v != row[k]:
                con.execute("INSERT INTO findings_history VALUES (?, ?, ?, ?, ?, ?)",
                            (row["id"], intel.stamp(), k, row[k], v, f.get("why")))
                con.execute(f"UPDATE findings SET {k} = ?, updated = ? WHERE id = ?",
                            (v, intel.stamp(), row["id"]))
        return row["id"]
    cur = con.execute(
        "INSERT INTO findings (noted, kind, statement, category, area, evidence, confidence, "
        "source, url, collected, limitations, relevance, hypothesis, updated, applies) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (intel.stamp(), category, statement, category, area, fields["evidence"],
         fields["confidence"], fields["source"], fields["url"],
         fields["collected"] or dt.date.today().isoformat(), fields["limitations"],
         fields["relevance"], fields["hypothesis"], intel.stamp(), fields["applies"]))
    return cur.lastrowid


def move(con, fid, category, why):
    assert category in CATEGORIES, category
    row = con.execute("SELECT * FROM findings WHERE id = ?", (fid,)).fetchone()
    if not row:
        raise SystemExit(f"no finding {fid}")
    if category == "validated" and not why:
        raise SystemExit("moving something to validated needs --why: the experiment or the "
                         "numbers that showed it")
    con.execute("INSERT INTO findings_history VALUES (?, ?, 'category', ?, ?, ?)",
                (fid, intel.stamp(), row["category"], category, why))
    con.execute("UPDATE findings SET category = ?, updated = ? WHERE id = ?",
                (category, intel.stamp(), fid))


def export(con):
    """The knowledge base as one file to read, written again each time."""
    out = ["# What PriorLine's marketing knows", "",
           f"Written {dt.date.today().isoformat()} from marketing.db. Edit through "
           "`marketing_strategy.py learn`, not here: this file is written over.", "",
           "The drawers, in order of how much weight each carries: validated on our own "
           "account, preliminary on our own account, hypotheses nobody has tested, what "
           "outside sources report, what was tested and failed, and what was once done and "
           "is not any more.", ""]
    titles = {"validated": "Validated on our own account",
              "preliminary": "Preliminary, from our own account",
              "hypothesis": "Hypotheses, untested",
              "external": "What outside sources report",
              "rejected": "Tested and rejected", "retired": "Retired"}
    for cat in CATEGORIES:
        rows = con.execute("SELECT * FROM findings WHERE category = ? ORDER BY area, id",
                           (cat,)).fetchall()
        out += [f"## {titles[cat]}", ""]
        if not rows:
            out += ["Nothing yet.", ""]
        for f in rows:
            out.append(f"### {f['id']}. {f['statement']}")
            out.append("")
            for label, key in (("Area", "area"), ("Evidence", "evidence"), ("Source", "source"),
                               ("Link", "url"), ("Collected", "collected"),
                               ("Limits", "limitations"), ("Why it matters here", "relevance"),
                               ("Confidence", "confidence"), ("To test", "hypothesis")):
                if f[key]:
                    out.append(f"- {label}: {f[key]}")
            for h in con.execute("SELECT * FROM findings_history WHERE finding_id = ? AND "
                                 "field = 'category' ORDER BY changed", (f["id"],)):
                out.append(f"- Moved from {h['old']} to {h['new']} on {h['changed'][:10]}"
                           + (f": {h['why']}" if h["why"] else ""))
            out.append("")
    out += ["## Active experiments", ""]
    for e in con.execute("SELECT * FROM experiments ORDER BY id"):
        out.append(f"- **{e['variable']}** ({e['status']}): {e['hypothesis']} Arms: "
                   f"{', '.join(json.loads(e['arms']))}."
                   + (f" Verdict: {e['verdict']}" if e["verdict"] else ""))
    out += ["", "## Decisions", ""]
    rows = con.execute("SELECT * FROM decisions ORDER BY id").fetchall()
    if not rows:
        out.append("None yet. Every video so far was made today's way or as an experiment arm.")
    for d in rows:
        out.append(f"- {d['at'][:10]}: {d['variable']} from {d['old']} to {d['new']}. "
                   f"{d['reason']}" + (" (undone " + d["undone"][:10] + ")" if d["undone"] else ""))
    KNOWLEDGE.parent.mkdir(parents=True, exist_ok=True)
    KNOWLEDGE.write_text("\n".join(out) + "\n", encoding="utf-8")
    return KNOWLEDGE


def decide(variable, arm, why):
    """Close an experiment and make one arm the way from now on."""
    con = intel.db()
    e = con.execute("SELECT * FROM experiments WHERE variable = ?", (variable,)).fetchone()
    if not e or variable not in DEFAULTS:
        raise SystemExit(f"no experiment on {variable}")
    if arm not in json.loads(e["arms"]):
        raise SystemExit(f"{arm} is not one of {e['arms']}")
    old = con.execute("SELECT arm FROM defaults WHERE variable = ?", (variable,)).fetchone()["arm"]
    read = evaluate(con, e)
    con.execute("INSERT INTO decisions (at, variable, old, new, reason, evidence, uid) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (intel.stamp(), variable, old, arm, why, json.dumps(read, default=str),
                 intel.decision_uid(variable, old, arm, why)))
    con.execute("UPDATE defaults SET arm = ?, since = ? WHERE variable = ?",
                (arm, intel.stamp(), variable))
    con.execute("UPDATE experiments SET status = 'closed', closed = ?, verdict = ? WHERE id = ?",
                (intel.stamp(), f"{arm}: {why}", e["id"]))
    # The next in line opens.
    for v in ORDER:
        nxt = con.execute("SELECT * FROM experiments WHERE variable = ?", (v,)).fetchone()
        if nxt and nxt["status"] == "open":
            break
        if nxt and nxt["status"] == "queued":
            con.execute("UPDATE experiments SET status = 'open', opened = ? WHERE id = ?",
                        (intel.stamp(), nxt["id"]))
            break
    con.commit()
    export(con)
    print(f"{variable} is now {arm} (was {old}). Strategy {version(con)}.")


def adapt(con=None):
    """Let a finished experiment change how videos are made, when and only
    when the evidence clears a bar well above the one for showing a number.

    The bar: every version has twice the posts and twice the reach needed to
    be compared at all, was posted on at least four different days, and the
    interval on the difference does not include zero. Short of all of that the
    way things are made stays as it is and the experiment keeps running.

    What it decides is written down with the numbers it was decided on, what
    could still be wrong with them, and how to undo it. With auto_decide off
    it says what it would have done and changes nothing.
    """
    own = con is None
    con = con or intel.db()
    said = []
    for e in con.execute("SELECT * FROM experiments WHERE status = 'open'").fetchall():
        if e["variable"] not in DEFAULTS:
            continue
        r = evaluate(con, e)
        if not r.get("enough") or not r.get("differences"):
            said.append(f"{e['variable']}: still collecting")
            continue
        thin = [a for a in r["arms"] if a["posts"] < 2 * MIN_ARM or a["reach"] < 2 * MIN_REACH
                or a["days"] < 4]
        clear = [d for d in r["differences"] if d["lo"] > 0 or d["hi"] < 0]
        if thin or not clear:
            said.append(f"{e['variable']}: compared, not settled")
            continue
        d = max(clear, key=lambda d: abs(d["difference"]))
        winner = d["arm"] if d["difference"] > 0 else d["against"]
        loser = d["against"] if winner == d["arm"] else d["arm"]
        arms = {a["arm"]: a for a in r["arms"]}
        why = (f"{winner} against {loser} on {LABEL[e['metric']]}: {d['relative']:+.0%}, interval "
               f"{d['lo']:+.3f} to {d['hi']:+.3f}, on {arms[winner]['posts']} and "
               f"{arms[loser]['posts']} posts read at a day old.")
        limits = (f"Posts were not randomised across players, games or hours. {winner} went up on "
                  f"{arms[winner]['days']} days at hours {arms[winner]['hours']}, {loser} on "
                  f"{arms[loser]['days']} days at hours {arms[loser]['hours']}. One account, one "
                  "season. Undo with `marketing_strategy.py rollback`.")
        if not intel.config()["auto_decide"]:
            said.append(f"{e['variable']}: would change to {winner} ({why}) but auto_decide is off")
            continue
        learn(con, f"{e['variable']}: {winner} does better than {loser}.", "validated",
              "method", evidence=why, limitations=limits, source="own account, experiment",
              confidence="settled by the rule in adapt(); see the limits",
              relevance="Videos are made this way from now on.")
        con.commit()
        decide(e["variable"], winner, why + " " + limits)
        said.append(f"{e['variable']}: now {winner}")
    if own:
        con.close()
    return "; ".join(said) or "nothing open"


def rollback():
    con = intel.db()
    d = con.execute("SELECT * FROM decisions WHERE undone IS NULL ORDER BY id DESC").fetchone()
    if not d:
        raise SystemExit("no decision to undo")
    con.execute("UPDATE decisions SET undone = ? WHERE id = ?", (intel.stamp(), d["id"]))
    con.execute("UPDATE defaults SET arm = ?, since = ? WHERE variable = ?",
                (d["old"], intel.stamp(), d["variable"]))
    con.execute("UPDATE experiments SET status = 'open', closed = NULL, verdict = NULL "
                "WHERE variable = ?", (d["variable"],))
    # Whatever opened in its place goes back to waiting: one at a time.
    if d["variable"] in ORDER:
        for v in ORDER[ORDER.index(d["variable"]) + 1:]:
            con.execute("UPDATE experiments SET status = 'queued' WHERE variable = ? AND "
                        "status = 'open'", (v,))
    con.commit()
    export(con)
    print(f"{d['variable']} is back to {d['old']} and its experiment is open again.")


# -------------------------------------------------------------- evaluation

def metric(r, name):
    try:
        if name == "watched":
            return r["avg_watch_seconds"] / r["seconds"]
        if name == "watch_seconds":
            return r["avg_watch_seconds"]
        if name == "engaged":
            return sum(r[k] or 0 for k in ("likes", "comments", "shares", "saves")) / r["reach"]
        if name == "shared":
            return (r["shares"] or 0) / r["reach"]
        return r[name]
    except (TypeError, ZeroDivisionError):
        return None


LABEL = {"watched": "share of the video watched", "watch_seconds": "seconds watched",
         "engaged": "interactions per person reached", "shared": "shares per person reached"}


def posts(con, age=AGE):
    """Every post tied to a video, with its numbers at one age. `age` None is
    the latest reading whatever its age, for looking and never for comparing.

    Readings are found by the post's own id. They were found by the id kept
    on the video, which is empty after a record is restored or moved, and then
    every tied post came back with no numbers at all."""
    out = []
    for a in con.execute("SELECT a.*, m.kind AS media_kind, m.media_id AS post_id, "
                         "m.posted_at AS post_at FROM assets a JOIN media m "
                         "ON m.asset_id = a.id").fetchall():
        if age is None:
            s = con.execute("SELECT * FROM snapshots WHERE media_id = ? ORDER BY taken_at DESC",
                            (a["post_id"],)).fetchone()
        else:
            s = con.execute("SELECT * FROM snapshots WHERE media_id = ? AND bucket = ? AND "
                            "hours_live < ? ORDER BY taken_at", (a["post_id"], age, LATE if
                                                                 age == AGE else 1e9)).fetchone()
        if s:
            row = {**dict(s), **{k: a[k] for k in a.keys()}}
            row["posted_at"] = a["posted_at"] or a["post_at"]
            row["arms"] = {**json.loads(a["arms"] or "{}"), "format": a["format"]}
            out.append(row)
    return out


def interval(a, b, draws=4000):
    """A 95% interval on mean(b) - mean(a), by resampling the posts."""
    rng = random.Random(7)
    diffs = sorted(statistics.fmean(rng.choices(b, k=len(b))) - statistics.fmean(rng.choices(a, k=len(a)))
                   for _ in range(draws))
    return diffs[int(0.025 * draws)], diffs[int(0.975 * draws)]


def evaluate(con, e, rows=None):
    """One experiment, read honestly: how many posts an arm, whether that is
    enough to compare at all, and if it is, the interval on the difference."""
    arms = json.loads(e["arms"])
    rows = posts(con) if rows is None else rows
    rows = [r for r in rows if applies(e, r["format"])]
    out = {"variable": e["variable"], "metric": e["metric"], "arms": [], "status": e["status"]}
    values = {}
    for arm in arms:
        g = [r for r in rows if r["arms"].get(e["variable"]) == arm]
        vals = [v for v in (metric(r, e["metric"]) for r in g) if v is not None]
        values[arm] = vals
        out["arms"].append({"arm": arm, "posts": len(vals),
                            "reach": sum(r["reach"] or 0 for r in g),
                            "mean": statistics.fmean(vals) if vals else None,
                            "median": statistics.median(vals) if vals else None,
                            "hours": sorted({(dt.datetime.fromisoformat(r["posted_at"]).hour
                                              if r["posted_at"] else -1) for r in g}),
                            "days": len({(r["posted_at"] or "")[:10] for r in g})})
    if e["variable"] == "format":
        made = {arm: con.execute("SELECT COUNT(*) c FROM assets WHERE format = ?",
                                 (arm,)).fetchone()["c"] for arm in arms}
    else:
        made = {arm: con.execute("SELECT COUNT(*) c FROM assets WHERE json_extract(arms, ?) = ?",
                                 (f"$.{e['variable']}", arm)).fetchone()["c"] for arm in arms}
    out["made"] = made
    short = [a for a in out["arms"] if a["posts"] < MIN_ARM or a["reach"] < MIN_REACH]
    if short:
        out["read"] = ("Too little to compare. Each arm needs "
                       f"{MIN_ARM} posts read at a day old and {MIN_REACH} people reached; "
                       + ", ".join(f"{a['arm']} has {a['posts']} and {a['reach']:.0f}"
                                   for a in out["arms"]) + ".")
        out["enough"] = False
        return out
    out["enough"] = True
    base = arms[0]
    lines = []
    for arm in arms[1:]:
        lo, hi = interval(values[base], values[arm])
        diff = statistics.fmean(values[arm]) - statistics.fmean(values[base])
        rel = diff / statistics.fmean(values[base]) if statistics.fmean(values[base]) else 0
        out.setdefault("differences", []).append(
            {"arm": arm, "against": base, "difference": diff, "lo": lo, "hi": hi, "relative": rel})
        if lo > 0 or hi < 0:
            lines.append(f"{arm} is {'above' if diff > 0 else 'below'} {base} by {rel:+.0%} "
                         f"(interval {lo:+.3f} to {hi:+.3f}, which does not include no "
                         "difference). Not yet a decision: check the arms were posted on "
                         "comparable days and players before deciding.")
        else:
            lines.append(f"No difference shown between {arm} and {base} ({rel:+.0%}, interval "
                         f"{lo:+.3f} to {hi:+.3f}). A true difference anywhere in that interval "
                         "is still possible.")
    out["read"] = " ".join(lines)
    return out


# -------------------------------------------------------------------- site

def site(days=28):
    """Traffic on priorline.io, when the key is saved. None when it is not
    set up or does not answer: the report says so and carries on."""
    f = CACHE / "site.json"
    token = os.environ.get("VISITS_TOKEN") or os.environ.get("ADMIN_TOKEN")
    if intel.OFFLINE[0]:
        return None
    if not f.exists() and not (intel.ON_SERVER and token):
        return None
    try:
        # On the server the API is this same process's neighbour and the
        # token is already in its environment.
        cfg = (json.loads(f.read_text(encoding="utf-8-sig")) if f.exists()
               else {"api": "http://localhost:8000/api/v1", "key": token})
        req = urllib.request.Request(
            f"{cfg.get('api', API)}/visits/summary?days={days}",
            headers={"User-Agent": "priorline-marketing", "X-Visits-Token": cfg["key"],
                     "X-Admin-Token": cfg["key"]})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except Exception as err:   # noqa: BLE001
        return {"error": str(err)}


def voice_used():
    """Characters of voice used and allowed this period, from the voice
    service's own count. The key is read and never shown."""
    f = CACHE / "elevenlabs.key"
    if not f.exists() or intel.OFFLINE[0]:
        return None
    try:
        req = urllib.request.Request("https://api.elevenlabs.io/v1/user/subscription",
                                     headers={"xi-api-key": f.read_text(encoding="utf-8").strip()})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.load(r)
        return {"used": d.get("character_count"), "limit": d.get("character_limit"),
                "resets": d.get("next_character_count_reset_unix")}
    except Exception:   # noqa: BLE001
        return None


# ------------------------------------------------------------------ report

def dash(v, how):
    return "-" if v is None else format(v, how)


def pct(v, places=0):
    return "-" if v is None else f"{100 * v:.{places}f}%"


def gather(con):
    """Everything the report and the dashboard both show, read once."""
    week = intel.stamp(intel.now() - dt.timedelta(days=7))
    latest = posts(con, None)
    at_age = posts(con)
    acct = con.execute("SELECT * FROM account ORDER BY taken_at DESC").fetchone()
    before = con.execute("SELECT * FROM account WHERE taken_at <= ? ORDER BY taken_at DESC",
                         (week,)).fetchone()
    return {
        "week": week, "latest": latest, "at_age": at_age, "account": acct, "before": before,
        "made": con.execute("SELECT * FROM assets ORDER BY made_at").fetchall(),
        "media": con.execute("SELECT * FROM media ORDER BY posted_at DESC").fetchall(),
        "experiments": [evaluate(con, e, at_age) | {"hypothesis": e["hypothesis"]}
                        for e in con.execute("SELECT * FROM experiments ORDER BY id").fetchall()],
        "decisions": con.execute("SELECT * FROM decisions ORDER BY id DESC").fetchall(),
        "findings": con.execute("SELECT * FROM findings ORDER BY id").fetchall(),
        "moved": con.execute("SELECT h.*, f.statement FROM findings_history h JOIN findings f "
                             "ON f.id = h.finding_id WHERE h.changed >= ? AND h.field = 'category'",
                             (week,)).fetchall(),
        "alerts": json.loads(intel.noted(con, "alerts") or "[]"),
        "health": {k: intel.noted(con, k) for k in ("api", "last_read", "token_kind",
                                                    "token_expires", "token_since", "backup",
                                                    "allowance_used")},
        "site": site(), "voice": voice_used(), "version": version(con),
        "jobs": [con.execute("SELECT * FROM jobs WHERE name = ? ORDER BY id DESC",
                             (n["name"],)).fetchone()
                 for n in con.execute("SELECT DISTINCT name FROM jobs ORDER BY name").fetchall()],
        "growth": con.execute("SELECT substr(taken_at, 1, 10) day, MAX(followers) followers "
                              "FROM account GROUP BY day ORDER BY day").fetchall(),
        "today": today_plan(con),
    }


def today_plan(con):
    """The day's ranked list and who is being talked about, when the content
    side has run. Empty when it has not: the report says so."""
    have = {r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"content_plan", "trends"} <= have:
        return {"day": None, "items": [], "trends": [], "found": None}
    day = con.execute("SELECT MAX(day) d FROM content_plan").fetchone()["d"]
    items = [json.loads(r["body"]) for r in con.execute(
        "SELECT body FROM content_plan WHERE day = ? ORDER BY rank", (day,))] if day else []
    tday = con.execute("SELECT MAX(day) d FROM trends").fetchone()["d"]
    trends = con.execute("SELECT * FROM trends WHERE day = ? AND source != 'headline' "
                         "ORDER BY CASE source WHEN 'looked up' THEN 0 ELSE 1 END, value DESC "
                         "LIMIT 14", (tday,)).fetchall() if tday else []
    return {"day": day, "items": items, "trends": trends, "found": intel.noted(con, "plan")}


def by_format(rows):
    out = []
    for fmt in sorted({r["format"] for r in rows}):
        g = [r for r in rows if r["format"] == fmt]
        w = [v for v in (metric(r, "watched") for r in g) if v is not None]
        s = [v for v in (metric(r, "watch_seconds") for r in g) if v is not None]
        e = [v for v in (metric(r, "engaged") for r in g) if v is not None]
        out.append({"format": fmt, "posts": len(g), "reach": sum(r["reach"] or 0 for r in g),
                    "watched": statistics.median(w) if w else None,
                    "seconds": statistics.median(s) if s else None,
                    "engaged": statistics.median(e) if e else None})
    return out


def after_decisions(con, d):
    """Whether the thing a decision changed got better afterwards. Posts made
    before against posts made after, same format rules, and the count beside
    it, because two posts either side prove nothing."""
    e = con.execute("SELECT * FROM experiments WHERE variable = ?", (d["variable"],)).fetchone()
    rows = [r for r in posts(con) if applies(e, r["format"])]
    vals = lambda g: [v for v in (metric(r, e["metric"]) for r in g) if v is not None]  # noqa: E731
    old = vals([r for r in rows if (r["posted_at"] or "") < d["at"]])
    new = vals([r for r in rows if (r["posted_at"] or "") >= d["at"]])
    if len(old) < MIN_ARM or len(new) < MIN_ARM:
        return f"too few posts either side to say ({len(old)} before, {len(new)} after)"
    return (f"{LABEL[e['metric']]} went from {statistics.fmean(old):.3f} on {len(old)} posts "
            f"to {statistics.fmean(new):.3f} on {len(new)}")


def report(quiet=False):
    con = intel.db()
    g = gather(con)
    today = dt.date.today().isoformat()
    week_posts = [m for m in g["media"] if m["posted_at"] >= g["week"]]
    out = [f"# Marketing intelligence, week to {today}", "",
           f"Strategy version {g['version']}. {len(g['made'])} videos made, "
           f"{len(g['media'])} posts on the account, {len(week_posts)} of them this week, "
           f"{len(g['latest'])} tied to a video with numbers."]
    if g["account"]:
        was = f" (was {g['before']['followers']:.0f} a week ago)" if g["before"] else ""
        out.append(f"Followers: {g['account']['followers']:.0f}{was}.")
    for a in g["alerts"]:
        out.append(f"**Needs me:** {a}")

    out += ["", "## What worked and what did not", ""]
    if not g["latest"]:
        out.append("No post tied to a video has numbers yet.")
    else:
        out += ["Latest reading of each post. Ages differ, so this is for looking at, not for "
                "comparing.", "",
                "| Posted | Video | Format | Seconds | Age | Reached | Views | Watched | "
                "Interactions per reach |", "|---|---|---|---|---|---|---|---|---|"]
        for r in sorted(g["latest"], key=lambda r: r["posted_at"] or "", reverse=True)[:25]:
            age = r["hours_live"] or 0
            out.append(f"| {(r['posted_at'] or '')[:10]} | {intel.stem(r['path']).replace('video-', '')} "
                       f"| {r['format']} | {r['seconds'] or 0:.0f} | "
                       f"{age / 24:.0f}d | {r['reach'] or 0:.0f} | {r['views'] or 0:.0f} | "
                       f"{pct(metric(r, 'watched'))} ({metric(r, 'watch_seconds') or 0:.1f}s) | "
                       f"{pct(metric(r, 'engaged'), 1)} |")
        out += ["", "By format, medians:", "",
                "| Format | Posts | Reached | Watched | Seconds watched | Interactions per reach |",
                "|---|---|---|---|---|---|"]
        for f in by_format(g["latest"]):
            few = " (too few to read)" if f["posts"] < MIN_ARM else ""
            out.append(f"| {f['format']}{few} | {f['posts']} | {f['reach']:.0f} | "
                       f"{pct(f['watched'])} | "
                       f"{dash(f['seconds'], '.1f')} | "
                       f"{pct(f['engaged'], 1)} |")
        out += ["", "Views are left out of every comparison on purpose: a pick on a famous "
                "player is seen more whatever the video does."]

    out += ["", "## Experiments", "",
            f"Read at {AGE} hours old, inside the formats each applies to. An arm needs "
            f"{MIN_ARM} posts and {MIN_REACH} people reached before it is compared, and "
            "passing that bar earns an interval, not a verdict.", ""]
    for e in g["experiments"]:
        out.append(f"**{e['variable']}** ({e['status']}, read on {LABEL[e['metric']]}). "
                   f"{e['hypothesis']}")
        out.append("")
        out.append("| Arm | Videos made | Posts read | Reached | Mean | Median |")
        out.append("|---|---|---|---|---|---|")
        for a in e["arms"]:
            out.append(f"| {a['arm']} | {e['made'][a['arm']]} | {a['posts']} | {a['reach']:.0f} | "
                       f"{dash(a['mean'], '.3f')} | {dash(a['median'], '.3f')} |")
        out += ["", e["read"], ""]

    out += ["## What changed, and whether it helped", ""]
    if not g["decisions"]:
        out.append("No decision has been made yet. Every video is today's way or an "
                   "experiment arm.")
    for d in g["decisions"]:
        out.append(f"- {d['at'][:10]}: {d['variable']} from {d['old']} to {d['new']}. "
                   f"{d['reason']} Since then: {after_decisions(con, d)}."
                   + (" Undone " + d["undone"][:10] + "." if d["undone"] else ""))

    out += ["", "## What was learned this week", ""]
    new = [f for f in g["findings"] if (f["noted"] or "") >= g["week"]]
    if not new and not g["moved"]:
        out.append("Nothing added or moved.")
    for h in g["moved"]:
        out.append(f"- Moved from {h['old']} to {h['new']}: {h['statement']}"
                   + (f" ({h['why']})" if h["why"] else ""))
    for cat in CATEGORIES:
        rows = [f for f in new if f["category"] == cat]
        if rows:
            out.append(f"- {len(rows)} added as {cat}: "
                       + "; ".join(f["statement"][:90] for f in rows[:6])
                       + (" ..." if len(rows) > 6 else ""))
    counts = {c: sum(1 for f in g["findings"] if f["category"] == c) for c in CATEGORIES}
    out += ["", "The knowledge base holds " + ", ".join(f"{n} {c}" for c, n in counts.items())
            + ". The whole of it is in marketing/knowledge.md."]

    out += ["", "## The site", ""]
    s = g["site"]
    if s is None:
        out.append("Not connected. Save the admin key in marketing/.cache/site.json to read "
                   "visits here.")
    elif s.get("error"):
        out.append(f"Could not be read: {s['error']}")
    else:
        out.append(f"Last {s['days']} days: {s['visitors']} visitors, {s['returning']} of them "
                   f"back on a second day, {s['views']} pages viewed, median visit "
                   f"{s.get('median_seconds') or 0:.0f} seconds.")
        if s.get("sources"):
            out += ["", "| Came from | Visitors | Pages |", "|---|---|---|"]
            out += [f"| {x['source']} | {x['visitors']} | {x['views']} |" for x in s["sources"][:10]]
        if s.get("campaigns"):
            out += ["", "Tagged links (directly attributable):", "",
                    "| Campaign | Visitors |", "|---|---|"]
            out += [f"| {x['campaign']} | {x['visitors']} |" for x in s["campaigns"][:10]]
        out += ["", "A visit with no referrer and no tag is counted as direct. Most taps from "
                "the Instagram app arrive that way, so Instagram is undercounted here and the "
                "tagged link in the bio is the only count of it to trust."]

    out += ["", "## What is still unknown", ""]
    unknown = []
    if not any(r.get("profile_visits") is not None for r in g["latest"]):
        unknown.append("Profile visits per reel: Instagram does not give them for reels "
                       "through the API. They can be typed in with `import`.")
    unknown.append("When inside a video viewers leave. Instagram gives the average only, "
                   "and the retention curve is in the app.")
    if s is None or (s or {}).get("error"):
        unknown.append("Whether any reel sends anyone to the site.")
    if g["account"] and (g["account"]["followers"] or 0) < 200:
        unknown.append(f"Almost everything about what works. At {g['account']['followers']:.0f} "
                       "followers a reel reaches a few dozen people, and the experiments above "
                       "will take many weeks of posting to say anything.")
    out += [f"- {u}" for u in unknown]

    out += ["", "## What is next", ""]
    for e in g["experiments"]:
        if e["status"] == "open":
            low = min(e["arms"], key=lambda a: a["posts"])
            out.append(f"- {e['variable']}: keep posting both ways. {low['arm']} has "
                       f"{low['posts']} of the {MIN_ARM} posts it needs.")
    out.append(f"- Adaptive selection (a bandit) waits until every arm of an experiment has "
               f"{BANDIT_AT} posts. Before that it would be learning from noise.")

    td = g["today"]
    if td["items"]:
        out += ["", f"## What to make ({td['day']})", ""]
        out += [f"{i}. {c['format']}: {c['subject'][:110]} ({c['rationale'][:120]})"
                for i, c in enumerate(td["items"], 1)]
    out += ["", "## Cost", ""]
    month = dt.date.today().isoformat()[:7]
    chars = sum(a["voice_chars"] or 0 for a in g["made"] if (a["made_at"] or "")[:7] == month)
    out.append(f"Voice this month: about {chars:,} characters across "
               f"{sum(1 for a in g['made'] if (a['made_at'] or '')[:7] == month)} videos.")
    if g["voice"] and g["voice"].get("limit"):
        out.append(f"The voice service counts {g['voice']['used']:,} of {g['voice']['limit']:,} "
                   "characters used this period.")

    out += ["", "## Health", ""]
    for k, v in g["health"].items():
        out.append(f"- {k.replace('_', ' ')}: {v or 'not known'}")
    export(con)
    con.close()
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"{today}.md"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    if not quiet:
        print("\n".join(out))
        print(f"\nwritten to {path}")
    return path


# --------------------------------------------------------------- dashboard

CSS = """
:root{--bg:#e4ecdc;--leaf:#eef3e8;--rule:#a9c2b5;--ink:#18213b;--dim:#4a556f;--accent:#14483b;
--red:#a31b1b;--cloth:#0f1a17;--gold:#cda64e}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 Georgia,'Iowan Old Style',serif}
header{background:var(--cloth);color:var(--gold);padding:18px 24px;display:flex;
justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px}
header h1{font-size:20px;margin:0;font-weight:600;letter-spacing:.02em}
header span{font:12px/1.4 ui-monospace,Consolas,monospace;opacity:.85}
main{max-width:1180px;margin:0 auto;padding:20px 16px 60px}
h2{font-size:17px;margin:34px 0 10px;border-bottom:1px solid var(--rule);padding-bottom:6px}
h2 em{color:var(--accent)}p{margin:8px 0;max-width:78ch}.dim{color:var(--dim)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.tile{background:var(--leaf);border:1px solid var(--rule);padding:12px 14px}
.tile b{display:block;font:600 24px/1.1 ui-monospace,Consolas,monospace}
.tile span{font-size:12px;color:var(--dim)}
.alert{background:#fff;border-left:4px solid var(--red);padding:10px 14px;margin:8px 0}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;background:var(--leaf);
font:13px/1.4 ui-monospace,Consolas,monospace}
th,td{padding:6px 10px;border-bottom:1px solid var(--rule);text-align:right;white-space:nowrap}
th:first-child,td:first-child,td.t,th.t{text-align:left;white-space:normal}
th{font-weight:600;color:var(--dim);font-size:11px;text-transform:uppercase;letter-spacing:.06em}
.bar{display:inline-block;height:8px;background:var(--accent);vertical-align:middle;margin-right:6px}
details{background:var(--leaf);border:1px solid var(--rule);margin:6px 0;padding:8px 12px}
summary{cursor:pointer}.tag{font:11px ui-monospace,Consolas,monospace;border:1px solid var(--rule);
padding:1px 6px;margin-right:6px;color:var(--dim)}
"""


class Raw(str):
    """Markup this file wrote itself, which may go into a page as it is.
    Everything else is escaped. A cell used to be trusted whenever it began
    with a span tag, wherever it came from, and headlines, captions and a
    model's notes all pass through here."""


def table(head, rows, text_cols=()):
    h = "".join(f"<th{' class=t' if i in text_cols else ''}>{html.escape(str(c))}</th>"
                for i, c in enumerate(head))
    b = "".join("<tr>" + "".join(
        f"<td{' class=t' if i in text_cols else ''}>"
        f"{c if isinstance(c, Raw) else html.escape(str(c))}</td>"
        for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f"<div class=wrap><table><tr>{h}</tr>{b}</table></div>"


def dashboard(quiet=False):
    con = intel.db()
    g = gather(con)
    esc = html.escape
    out = ["<!doctype html><html lang=en><head><meta charset=utf-8>"
           "<meta name=viewport content='width=device-width,initial-scale=1'>"
           "<meta name=robots content=noindex><title>PriorLine marketing</title>"
           f"<style>{CSS}</style></head><body>",
           f"<header><h1>PriorLine marketing</h1><span>written {intel.stamp()} UTC, "
           f"strategy {g['version']}, private</span></header><main>"]
    for a in g["alerts"]:
        out.append(f"<div class=alert>{esc(a)}</div>")
    acct = g["account"]
    reach = sum(r["reach"] or 0 for r in g["latest"])
    w = [v for v in (metric(r, "watched") for r in g["latest"]) if v is not None]
    s = g["site"] if g["site"] and not g["site"].get("error") else None
    tiles = [("followers", f"{acct['followers']:.0f}" if acct else "-"),
             ("posts on the account", len(g["media"])),
             ("videos made", len(g["made"])),
             ("people reached, tied posts", f"{reach:.0f}"),
             ("median share watched", pct(statistics.median(w)) if w else "-"),
             ("site visitors, 28 days", s["visitors"] if s else "not connected"),
             ("back on a second day", s["returning"] if s else "-")]
    out.append("<div class=tiles>" + "".join(
        f"<div class=tile><b>{esc(str(v))}</b><span>{esc(k)}</span></div>" for k, v in tiles) + "</div>")

    # The morning's summary, in words, from what is actually on file.
    td = g["today"]
    words = []
    if td["items"]:
        made = sum(1 for c in td["items"] if c.get("can_make"))
        trying = [c for c in td["items"] if any(
            v not in DEFAULTS.values() for v in (c.get("arms") or {}).values())]
        words.append(f"{td['found'].split(': ', 1)[-1].capitalize()} for {td['day']}. "
                     f"{len(trying)} of them would try a new version; the rest are made "
                     "today's way.")
    fmts = by_format(g["latest"])
    if len(fmts) > 1:
        best = max((f for f in fmts if f["watched"] is not None), key=lambda f: f["watched"])
        words.append(f"So far {best['format']} videos are watched furthest ({pct(best['watched'])} "
                     f"on {best['posts']} post(s)), which is too few to act on.")
    opened = [e for e in g["experiments"] if e["status"] == "open"]
    if opened:
        words.append("Being tried now: " + ", ".join(e["variable"] for e in opened)
                     + ". Waiting their turn: "
                     + (", ".join(e["variable"] for e in g["experiments"]
                                  if e["status"] == "queued") or "nothing") + ".")
    if words:
        out.append("<h2>Today</h2>" + "".join(f"<p>{esc(w)}</p>" for w in words))
    if td["items"]:
        out.append(f"<h2>What to make, <em>{esc(td['day'])}</em></h2>")
        out.append(table(["#", "Format", "Subject", "Why", "Score", "Version"],
                         [[i, c["format"], c["subject"][:90], c["rationale"][:140],
                           f"{c['score']:.2f}",
                           ", ".join(f"{k}={v}" for k, v in (c.get("arms") or {}).items()
                                     if v not in DEFAULTS.values()) or "today's way"]
                          for i, c in enumerate(td["items"], 1)], (1, 2, 3, 5)))
        out.append("<p class=dim>The commands to make each are in plan.md beside this file. "
                   "Rendering spends voice credits, so it stays something I start.</p>")
    if td["trends"]:
        out.append("<h2>Who is being talked about</h2>")
        out.append(table(["Player", "Signal", "What"],
                         [[r["subject"], r["source"], r["note"]] for r in td["trends"]], (0, 1, 2)))
        out.append("<p class=dim>Fantasy adds and drops from Sleeper, look-ups from Wikipedia "
                   "page views. These say who is on people's minds, not what anyone watched.</p>")
    if len(g["growth"]) > 1:
        out.append("<h2>Followers</h2>")
        out.append(table(["Day", "Followers"], [[r["day"], f"{r['followers']:.0f}"]
                                                for r in g["growth"][-14:]]))

    out.append("<h2>Posts, <em>latest reading</em></h2><p class=dim>Ages differ. For looking, "
               "not comparing.</p>")
    rows = []
    for r in sorted(g["latest"], key=lambda r: r["posted_at"] or "", reverse=True):
        share = metric(r, "watched") or 0
        rows.append([intel.stem(r["path"]).replace("video-", ""), r["format"],
                     (r["posted_at"] or "")[:10], f"{r['seconds'] or 0:.0f}s",
                     f"{(r['hours_live'] or 0) / 24:.0f}d", f"{r['reach'] or 0:.0f}",
                     f"{r['views'] or 0:.0f}",
                     Raw(f"<span class=bar style='width:{min(share, 1) * 80:.0f}px'></span>"
                         f"{share:.0%}"),
                     f"{metric(r, 'watch_seconds') or 0:.1f}s", pct(metric(r, "engaged"), 1),
                     " ".join(f"{k}={v}" for k, v in r["arms"].items() if k != "format")])
    out.append(table(["Video", "Format", "Posted", "Length", "Age", "Reached", "Views",
                      "Watched", "Seconds", "Interactions / reach", "Arms"], rows, (0, 1, 10))
               if rows else "<p>No post tied to a video has numbers yet.</p>")
    loose = [m for m in g["media"] if not m["asset_id"] and m["kind"] == "REELS"]
    if loose:
        out.append("<p><b>Reels not tied to a video</b> (their numbers are kept all the same):</p>")
        out.append(table(["Posted", "Caption opens", "Could be"],
                         [[m["posted_at"][:10], (m["caption"] or "").splitlines()[0][:90],
                           ", ".join(json.loads(m["candidates"] or "[]")) or "nothing on file"]
                          for m in loose], (1, 2)))

    out.append("<h2>By format, <em>medians</em></h2>")
    out.append(table(["Format", "Posts", "Reached", "Watched", "Seconds", "Interactions / reach"],
                     [[f["format"] + (" (too few)" if f["posts"] < MIN_ARM else ""), f["posts"],
                       f"{f['reach']:.0f}", pct(f["watched"]),
                       "-" if f["seconds"] is None else f"{f['seconds']:.1f}", pct(f["engaged"], 1)]
                      for f in by_format(g["latest"])]))

    out.append(f"<h2>Experiments, <em>read at {AGE} hours</em></h2>")
    for e in g["experiments"]:
        out.append(f"<details {'open' if e['status'] == 'open' else ''}><summary><b>"
                   f"{esc(e['variable'])}</b> <span class=tag>{esc(e['status'])}</span>"
                   f"{esc(e['hypothesis'])}</summary>")
        out.append(table(["Arm", "Made", "Posts read", "Reached", "Mean", "Median"],
                         [[a["arm"], e["made"][a["arm"]], a["posts"], f"{a['reach']:.0f}",
                           "-" if a["mean"] is None else f"{a['mean']:.3f}",
                           "-" if a["median"] is None else f"{a['median']:.3f}"]
                          for a in e["arms"]]))
        out.append(f"<p>{esc(e['read'])}</p></details>")

    out.append("<h2>What to make next</h2>")
    for fmt in ("pick", "called", "receipt", "best"):
        arms = assign(con, fmt)
        out.append(f"<p><span class=tag>{fmt}</span>"
                   + esc(", ".join(f"{k}: {v}" for k, v in arms.items())) + "</p>")

    out.append("<h2>The site, <em>last 28 days</em></h2>")
    if g["site"] is None:
        out.append("<p>Not connected. Save the admin key in marketing/.cache/site.json.</p>")
    elif g["site"].get("error"):
        out.append(f"<p>Could not be read: {esc(g['site']['error'])}</p>")
    else:
        out.append(f"<p>{s['visitors']} visitors, {s['returning']} back on a second day, "
                   f"{s['views']} pages, median visit {s.get('median_seconds') or 0:.0f}s.</p>")
        out.append(table(["Came from", "Visitors", "Pages"],
                         [[x["source"], x["visitors"], x["views"]] for x in s.get("sources", [])]))
        if s.get("campaigns"):
            out.append(table(["Tagged link", "Visitors"],
                             [[x["campaign"], x["visitors"]] for x in s["campaigns"]]))
        out.append(table(["Page", "Views", "Visitors", "Landed here", "Median seconds"],
                         [[x["path"], x["views"], x["visitors"], x.get("landings", 0),
                           f"{x.get('median_seconds') or 0:.0f}"] for x in s.get("pages", [])], (0,)))

    out.append("<h2>What is known</h2>")
    for cat in CATEGORIES:
        rows = [f for f in g["findings"] if f["category"] == cat]
        if not rows:
            continue
        out.append(f"<details {'open' if cat in ('validated', 'preliminary') else ''}><summary>"
                   f"<b>{cat}</b> ({len(rows)})</summary>")
        for f in rows:
            # Only a web address becomes a link. Anything else is shown as text.
            safe = str(f["url"] or "").startswith(("https://", "http://"))
            link = (f" <a href='{esc(f['url'])}' rel='noreferrer noopener'>"
                    f"{esc(f['source'] or 'source')}</a>"
                    if safe else (f" ({esc(f['source'])})" if f["source"] else ""))
            out.append(f"<p><span class=tag>{esc(f['area'] or '')}</span>{esc(f['statement'])}"
                       f"{link}<br><span class=dim>{esc(f['confidence'] or '')}"
                       + (f". To test: {esc(f['hypothesis'])}" if f["hypothesis"] else "")
                       + "</span></p>")
        out.append("</details>")

    out.append("<h2>Decisions</h2>")
    if not g["decisions"]:
        out.append("<p>None yet.</p>")
    for d in g["decisions"]:
        out.append(f"<p>{d['at'][:10]}: {esc(d['variable'])} from {esc(d['old'])} to "
                   f"{esc(d['new'])}. {esc(d['reason'])} Since: {esc(after_decisions(con, d))}.</p>")

    out.append("<h2>Cost and health</h2>")
    month = dt.date.today().isoformat()[:7]
    chars = sum(a["voice_chars"] or 0 for a in g["made"] if (a["made_at"] or "")[:7] == month)
    rows = [["voice written this month, characters", f"{chars:,}"]]
    if g["voice"] and g["voice"].get("limit"):
        rows.append(["voice service, used of allowed", f"{g['voice']['used']:,} of {g['voice']['limit']:,}"])
    rows += [[k.replace("_", " "), v or "not known"] for k, v in g["health"].items()]
    out.append(table(["", ""], rows, (0, 1)))
    have = {r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    cfg = intel.config()
    if "queue" in have:
        out.append("<h2>The production queue</h2>")
        rows = con.execute("SELECT * FROM queue ORDER BY id DESC LIMIT 20").fetchall()
        p = cfg["production"]
        out.append(f"<p class=dim>Up to {p['max_videos_per_day']} a day, "
                   f"${p['max_spend_per_day']:.2f} a day and ${p['max_spend_per_month']:.2f} a "
                   f"month on voice, nothing scoring under {p['min_score']}. "
                   + ("<b>Everything is stopped.</b>" if cfg["stop"] else
                      "Rendering is off." if not p["on"] else "Rendering is on.") + "</p>")
        out.append(table(["Day", "Format", "Subject", "State", "Note"],
                         [[r["day"], r["format"], r["subject"][:80], r["status"], r["note"] or ""]
                          for r in rows], (1, 2, 3, 4)) if rows else "<p>Nothing queued yet.</p>")
    if "spend" in have:
        month = intel.now().strftime("%Y-%m-01")
        day = intel.now().strftime("%Y-%m-%d")
        out.append("<h2>Money</h2>")
        rows = []
        for kind, limits in (("voice", cfg["production"]), ("research", cfg["research"])):
            d = con.execute("SELECT COALESCE(SUM(dollars), 0) s FROM spend WHERE kind = ? AND "
                            "at >= ?", (kind, day)).fetchone()["s"]
            m = con.execute("SELECT COALESCE(SUM(dollars), 0) s FROM spend WHERE kind = ? AND "
                            "at >= ?", (kind, month)).fetchone()["s"]
            rows.append([kind, f"${d:.2f} of ${limits['max_spend_per_day']:.2f}",
                         f"${m:.2f} of ${limits['max_spend_per_month']:.2f}"])
        out.append(table(["", "Today", "This month"], rows, (0,)))
        out.append("<p class=dim>Research is priced from the tokens each call reports. Voice "
                   "is an estimate from characters spoken; the voice service's own count is "
                   "under Cost and health.</p>")
    if g["jobs"]:
        out.append("<h2>Scheduled work, <em>last run of each</em></h2>")
        out.append(table(["Job", "Result", "Finished (UTC)", "Said"],
                         [[j["name"], "ok" if j["ok"] else "FAILED", j["ended"] or "running",
                           j["note"] or ""] for j in g["jobs"]], (0, 1, 3)))
    out.append("</main></body></html>")
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / "dashboard.html"
    path.write_text("\n".join(out), encoding="utf-8")
    con.close()
    try:
        import post_outbox
        import shutil
        box = post_outbox.where()
        if box and intel.DB[0] == CACHE / "marketing.db":
            keep = box.parent / "PriorLine Marketing Record"
            keep.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, keep / path.name)
    except Exception:   # noqa: BLE001
        pass
    if not quiet:
        print(f"written to {path}")
    return path


# -------------------------------------------------------------------- tests

def selftest(tmp):
    global KNOWLEDGE
    KNOWLEDGE = Path(tmp) / "knowledge.md"
    con = intel.db()
    # Captions: three shapes, none in the first person, the contrary number in all.
    parts = ["Test Player, on Sunday! The book says 3.5 catches. Over, or under? Let's break it down.",
             "First up. Player gets 20 percent of the targets. That's 6.1 a game.",
             "And here's the big one. The Lions allow 7.2 catches a game to his position.",
             "The case against. The defence allows the fewest catches. We still like the over.",
             "So here's the play. Our number is 4.4, the line is 3.5. We're going over 3.5 catches!",
             "Every pick, graded in public, win or lose, at prior line dot I O."]
    meta = {"format": "pick", "player": "Test Player", "game": "Bears at Lions", "parts": parts,
            "script": " ".join(parts)}
    for style in ("detail", "short", "question"):
        c = caption(meta, style, "board")
        assert "fewest catches" in c and "Our model's number is 4.4 against a line of 3.5." in c, c
        assert not re.search(r"\b(I|I'm|my|My)\b", c) and "!" not in c, c
        assert "#TestPlayer #Bears #Lions" in c and "full board" in c
    assert caption(meta, "question").startswith("Test Player: over or under 3.5 catches?")
    assert len(caption(meta, "short")) < len(caption(meta, "detail"))
    e = {"hit": 0.581, "picks": 370, "needed": 0.591}
    line = elite_line(e)
    assert "58.1%" in line and "370" in line and "59.1%" in line and "short of" in line
    called = {"format": "called", "player": "Test Player", "facts": {"elite": e}, "parts": [
        "Didn't think Test Player would stay under 64.5 rushing yards on Thursday? PriorLine did! He finished with 7.",
        "This was one of our elite picks, and those have been right 58 percent of the time this season.",
        "PriorLine said under: our number was 60.9. Here's why. Player takes 41 percent of the carries.",
        "It wasn't all one way. The Cowboys allow 5.0 yards a carry."], "script": "x"}
    c = caption(called, "short")
    assert "58 percent" not in c and "58%" not in c and "needed 59.1%" in c and "5.0 yards" in c, c
    assert caption(called, "question").startswith("Who had Test Player under 64.5 rushing yards")
    assert sentences("C.J. Stroud threw 2.5 a game. Then he stopped.") == [
        "C.J. Stroud threw 2.5 a game.", "Then he stopped."]
    # Assignment keeps arms even and does not tie two variables together.
    for n in range(40):
        arms = assign(con, "pick")
        con.execute("INSERT INTO assets (id, format, arms, made_at, path) VALUES (?, 'pick', ?, ?, ?)",
                    (f"t{n}", json.dumps(arms), intel.stamp(), f"x/2026-01-01-t/video-{n}.mp4"))
    made = [json.loads(r["arms"]) for r in con.execute("SELECT arms FROM assets WHERE id LIKE 't%'")]
    for v in ("hook", "reveal", "length", "caption"):
        counts = [sum(1 for m in made if m[v] == a) for a in {m[v] for m in made}]
        assert max(counts) - min(counts) <= 2, (v, counts)
    both = sum(1 for m in made if (m["hook"] == "number first") == (m["reveal"] == "pick first"))
    assert 8 <= both <= 32, both
    # Too few posts: no comparison is offered, whatever the numbers say.
    e_row = con.execute("SELECT * FROM experiments WHERE variable = 'hook'").fetchone()
    fake = [{"format": "pick", "arms": {"hook": a}, "avg_watch_seconds": w, "seconds": 60,
             "reach": 100, "posted_at": "2026-11-01T18:00:00"}
            for a, w in (("player first", 6), ("number first", 30))]
    assert not evaluate(con, e_row, fake)["enough"]
    # Enough posts and a real gap: an interval that excludes zero.
    rng = random.Random(1)
    fake = [{"format": "pick", "arms": {"hook": a}, "avg_watch_seconds": rng.gauss(m, 2),
             "seconds": 60, "reach": 100, "posted_at": "2026-11-01T18:00:00"}
            for a, m in (("player first", 8), ("number first", 16)) for _ in range(12)]
    got = evaluate(con, e_row, fake)
    assert got["enough"] and got["differences"][0]["lo"] > 0, got
    same = [dict(r, avg_watch_seconds=rng.gauss(10, 3)) for r in fake]
    d = evaluate(con, e_row, same)["differences"][0]
    assert d["lo"] < 0 < d["hi"], d
    # Knowledge: versioned, and validated needs a reason.
    fid = learn(con, "Receipts are watched longer than picks.", "hypothesis", "formats",
                evidence="3 reels", confidence="very low", source="own account")
    move(con, fid, "preliminary", "first three reels")
    try:
        move(con, fid, "validated", "")
        raise AssertionError("validated without a reason")
    except SystemExit:
        pass
    assert con.execute("SELECT COUNT(*) FROM findings_history WHERE finding_id = ?",
                       (fid,)).fetchone()[0] == 1
    con.commit()
    con.close()
    # A decision changes what is made next, and can be undone.
    v0 = version(intel.db())
    decide("length", "short", "test")
    c2 = intel.db()
    assert assign(c2, "pick")["length"] == "short" and version(c2) == v0 + 1
    c2.close()
    rollback()
    c3 = intel.db()
    assert version(c3) == v0
    assert "Receipts are watched longer" in export(c3).read_text(encoding="utf-8")
    c3.close()
    report()
    dashboard()
    # Text from outside is shown, never run. A caption, a headline and a
    # finding that all try to be markup come out as the characters they are.
    con = intel.db()
    bad = "<span onmouseover=alert(1)>x</span><script>alert(2)</script>"
    con.execute("INSERT INTO media (media_id, kind, posted_at, caption, first_seen) VALUES "
                "('evil', 'REELS', ?, ?, ?)", (intel.stamp(), bad, intel.stamp()))
    learn(con, bad + " finding", "external", "hooks", source=bad, url="javascript:alert(3)")
    con.commit()
    con.close()
    page = dashboard(quiet=True).read_text(encoding="utf-8")
    assert "<script>alert(2)</script>" not in page and "<span onmouseover" not in page
    assert "&lt;script&gt;alert(2)" in page and "href='javascript:" not in page
    assert "<span class=bar" in table(["a"], [[Raw("<span class=bar></span>1%")]])
    assert "&lt;span" in table(["a"], [["<span class=bar></span>"]])
    # A post tied to a video whose own reel id is empty, as after a restore,
    # still has its numbers.
    con = intel.db()
    posted = intel.stamp(intel.now() - dt.timedelta(days=2))
    con.execute("INSERT INTO assets (id, format, arms, made_at, path, seconds) VALUES "
                "('R1', 'pick', '{}', ?, 'x/2026-01-01-r/video-r.mp4', 60)", (posted,))
    con.execute("INSERT INTO media (media_id, kind, posted_at, asset_id, first_seen) VALUES "
                "('RM1', 'REELS', ?, 'R1', ?)", (posted, posted))
    intel.snapshot(con, "RM1", "R1", posted, {"reach": 30, "avg_watch_seconds": 9}, "t",
                   dt.datetime.fromisoformat(posted) + dt.timedelta(hours=25))
    con.commit()
    got = [r for r in posts(con) if r["id"] == "R1"]
    assert len(got) == 1 and got[0]["reach"] == 30 and got[0]["posted_at"] == posted
    # The caption test is measured against the caption in use today.
    cap = con.execute("SELECT arms FROM experiments WHERE variable = 'caption'").fetchone()[0]
    assert json.loads(cap)[0] == DEFAULTS["caption"]
    con.execute("DELETE FROM assets WHERE id = 'R1'")
    con.execute("DELETE FROM media WHERE media_id IN ('RM1', 'evil')")
    con.execute("DELETE FROM snapshots WHERE media_id = 'RM1'")
    con.commit()
    con.close()
    # The loop. Sixteen posts each way over five days, one way clearly better.
    con = intel.db()
    con.execute("DELETE FROM assets WHERE id LIKE 't%'")
    rng = random.Random(4)
    for n in range(36):
        arm = "player first" if n % 2 else "number first"
        aid, mid = f"L{n}", f"LM{n}"
        posted = intel.stamp(intel.now() - dt.timedelta(days=2 + n % 5, hours=n % 3))
        con.execute("INSERT INTO assets (id, format, arms, made_at, path, seconds, reel_id, "
                    "posted_at) VALUES (?, 'pick', ?, ?, ?, 60, ?, ?)",
                    (aid, json.dumps({"hook": arm}), posted, f"x/2026-01-01-l/video-{n}.mp4",
                     mid, posted))
        con.execute("INSERT INTO media (media_id, kind, posted_at, asset_id, first_seen) "
                    "VALUES (?, 'REELS', ?, ?, ?)", (mid, posted, aid, posted))
        intel.snapshot(con, mid, aid, posted, {"reach": 40, "avg_watch_seconds": rng.gauss(
            16 if arm == "number first" else 8, 2)}, "t",
            dt.datetime.fromisoformat(posted) + dt.timedelta(hours=25))
    con.commit()
    assert assign(con, "pick")["hook"] in ("player first", "number first")
    v1 = version(con)
    intel.configure("auto_decide", False)
    assert "auto_decide is off" in adapt(con) and version(con) == v1
    intel.configure("auto_decide", True)
    said = adapt(con)
    assert "hook: now number first" in said, said
    c4 = intel.db()
    assert assign(c4, "pick")["hook"] == "number first" and version(c4) == v1 + 1
    won = c4.execute("SELECT * FROM findings WHERE statement LIKE 'hook: number first%'").fetchone()
    assert won["category"] == "validated" and "interval" in won["evidence"]
    # The next thing in line opens by itself, and the change can be undone.
    assert c4.execute("SELECT status FROM experiments WHERE variable = 'length'").fetchone()[0] == "open"
    c4.close()
    rollback()
    c5 = intel.db()
    assert c5.execute("SELECT arm FROM defaults WHERE variable = 'hook'").fetchone()[0] == "player first"
    # Too little, or no clear gap: nothing changes.
    c5.execute("DELETE FROM snapshots WHERE media_id IN (SELECT media_id FROM media WHERE "
               "asset_id IN ('L1', 'L3', 'L5', 'L7', 'L9', 'L11', 'L13', 'L15', 'L17', 'L19'))")
    c5.commit()
    assert "hook: now" not in adapt(c5)
    c5.close()
    con.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("experiments", "rollback", "research", "report", "dashboard", "adapt"):
        sub.add_parser(name)
    p = sub.add_parser("plan")
    p.add_argument("format")
    p = sub.add_parser("decide")
    p.add_argument("variable")
    p.add_argument("arm")
    p.add_argument("--why", required=True)
    p = sub.add_parser("learn")
    p.add_argument("action", choices=["list", "add", "move", "import", "export"])
    p.add_argument("target", nargs="?")
    p.add_argument("--to")
    p.add_argument("--why", default="")
    p.add_argument("--category", default="hypothesis")
    p.add_argument("--area", default="method")
    for f in ("evidence", "confidence", "source", "url", "limitations", "relevance", "hypothesis"):
        p.add_argument(f"--{f}")
    a = ap.parse_args()
    if a.cmd == "plan":
        show_plan(plan(a.format))
    elif a.cmd == "experiments":
        con = intel.db()
        for e in con.execute("SELECT * FROM experiments ORDER BY id").fetchall():
            r = evaluate(con, e)
            print(f"{e['variable']} ({e['status']}): {r['read']}")
    elif a.cmd == "decide":
        decide(a.variable, a.arm, a.why)
    elif a.cmd == "rollback":
        rollback()
    elif a.cmd == "adapt":
        print(adapt())
    elif a.cmd == "research":
        con = intel.db()
        for area, q in QUESTIONS.items():
            last = con.execute("SELECT MAX(collected) m, COUNT(*) c FROM findings WHERE "
                               "category = 'external' AND area = ?", (area,)).fetchone()
            print(f"{area:<12} {last['c']:>2} on file, last {last['m'] or 'never'}\n    {q}")
    elif a.cmd == "report":
        report()
    elif a.cmd == "dashboard":
        dashboard()
    elif a.cmd == "learn":
        con = intel.db()
        if a.action == "list":
            for f in con.execute("SELECT * FROM findings ORDER BY category, area, id"):
                print(f"{f['id']:>3}  {f['category']:<11} {f['area'] or '':<11} {f['statement'][:100]}")
        elif a.action == "add":
            fid = learn(con, a.target, a.category, a.area, **{
                k: getattr(a, k) for k in ("evidence", "confidence", "source", "url",
                                           "limitations", "relevance", "hypothesis")})
            print(f"finding {fid}")
        elif a.action == "move":
            move(con, int(a.target), a.to, a.why)
        elif a.action == "import":
            rows = json.loads(Path(a.target).read_text(encoding="utf-8"))
            for r in rows:
                learn(con, r.pop("statement"), r.pop("category", "external"),
                      r.pop("area", "method"), **r)
            print(f"{len(rows)} finding(s) read")
        con.commit()
        print(f"knowledge written to {export(con)}")


if __name__ == "__main__":
    main()
