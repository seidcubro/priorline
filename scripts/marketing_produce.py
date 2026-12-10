"""Making the day's videos without being asked, inside a budget.

The server decides what is worth making and keeps a queue. My machine, which
has the fonts, the photographs, the beat and the voice, takes from that queue
whenever it is on, renders, checks what it made, and puts the finished video
and its caption in the Drive outbox. Posting is still mine.

    python scripts/marketing_produce.py fill       server: queue today's videos
    python scripts/marketing_produce.py work       my machine: render what is queued
    python scripts/marketing_produce.py queue      what is waiting, done and failed
    python scripts/marketing_produce.py selftest

Why the rendering is not on the server: a video is 1,800 full-size frames drawn
one at a time, and the server is two shared cores that retrain every model on
Tuesday and rebuild the board every hour. The beat, the fonts and the cache of
player photographs are also only on my machine. The queue is the answer to
that: it is kept on the server, so nothing is lost while my machine is off,
and a video that was started and never finished goes back in the line.

What it is allowed to do is set in the config (marketing_intel.py config):
how many a day, how much a day and a month, which formats, the lowest score
worth making, how much of the day may be given to trying a new version, and a
stop switch that ends all of it at once.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import marketing_content as content
import marketing_intel as intel
import marketing_research as research
import marketing_strategy as strategy

CLAIM_HOURS = 3          # a video taken and not finished in this long is queued again
TRIES = 2                # then it is marked failed and left for me to look at
LONGEST = 90             # seconds: past this Instagram does not recommend a reel
SHORTEST = 6

SCHEMA = """
CREATE TABLE IF NOT EXISTS queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, created TEXT, format TEXT, subject TEXT,
    body TEXT, status TEXT DEFAULT 'queued', claimed TEXT, finished TEXT, tries INTEGER DEFAULT 0,
    note TEXT, asset_id TEXT, dollars REAL);
"""


def db():
    con = research.db()
    have = {r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "queue" not in have:
        con.executescript(SCHEMA)
    return con


def estimate(fmt, cfg):
    return content.CHARS.get(fmt, 700) / 1000 * cfg["voice_dollars_per_1000_chars"]


# -------------------------------------------------------------- the server

def fill(con=None):
    """Put today's videos in the queue: the best of the plan that the config
    allows and the budget covers. Run twice, it adds nothing the second time."""
    con = con or db()
    whole = intel.config()
    cfg = whole["production"]
    if whole["stop"] or not cfg["on"]:
        return "off"
    day, items = content.latest(con)
    if not items:
        return "no plan to choose from"
    have = con.execute("SELECT COUNT(*) c FROM queue WHERE day = ? AND status != 'skipped'",
                       (day,)).fetchone()["c"]
    waiting = con.execute("SELECT COALESCE(SUM(dollars), 0) s FROM queue WHERE "
                          "status IN ('queued', 'claimed')").fetchone()["s"]
    added, why_not = 0, []
    for c in items:
        if have + added >= cfg["max_videos_per_day"]:
            break
        if c["format"] not in cfg["formats"] or not c.get("can_make"):
            continue
        if c["score"] < cfg["min_score"]:
            why_not.append(f"{c['subject'][:40]} scored {c['score']:.2f}")
            continue
        if con.execute("SELECT 1 FROM queue WHERE subject = ? AND format = ? AND created >= ? "
                       "AND status != 'failed'", (c["subject"], c["format"], intel.stamp(
                           intel.now() - dt.timedelta(days=7)))).fetchone():
            continue
        cost = estimate(c["format"], cfg)
        no = research.room(con, "voice", waiting + cost, cfg)
        if no:
            why_not.append(no)
            break
        # Only so much of a day goes to trying something new. Past that share
        # a video is made today's way and is not a reading of any version.
        arms = dict(c.get("arms") or {})
        tried = con.execute("SELECT body FROM queue WHERE day = ?", (day,)).fetchall()
        new = sum(1 for t in tried if json.loads(t["body"]).get("trying"))
        trying = any(v != strategy.DEFAULTS.get(k) for k, v in arms.items())
        if trying and new + 1 > max(1, round(cfg["experiment_share"] * cfg["max_videos_per_day"])):
            arms = {k: strategy.DEFAULTS.get(k, v) for k, v in arms.items()}
            trying = False
        body = {**c, "arms": arms, "trying": trying,
                "known": [f["id"] for f in con.execute(
                    "SELECT id FROM findings WHERE category IN ('validated', 'preliminary') "
                    "OR applies LIKE ?", (f'%"{c["format"]}"%',))]}
        con.execute("INSERT INTO queue (day, created, format, subject, body, dollars) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (day, intel.stamp(), c["format"], c["subject"], json.dumps(body), cost))
        waiting += cost
        added += 1
    con.commit()
    return f"{added} queued" + (f"; held back: {'; '.join(why_not[:3])}" if why_not else "")


def take(con=None):
    """Hand the next video to whoever asks, and remember that it was taken.
    One that was taken long ago and never finished is handed out again.

    The whole of it happens inside one write lock, taken before anything is
    read. Without that, two askers could both read the same video as next
    before either marked it taken, and it would be rendered and paid for
    twice."""
    con = con or db()
    if intel.config()["stop"] or not intel.config()["production"]["on"]:
        return None
    con.commit()
    con.execute("BEGIN IMMEDIATE")
    stale = intel.stamp(intel.now() - dt.timedelta(hours=CLAIM_HOURS))
    con.execute("UPDATE queue SET status = 'queued', note = 'taken and not finished; queued again' "
                "WHERE status = 'claimed' AND claimed < ? AND tries < ?", (stale, TRIES))
    con.execute("UPDATE queue SET status = 'failed', finished = ?, note = 'taken twice and never "
                "finished' WHERE status = 'claimed' AND claimed < ? AND tries >= ?",
                (intel.stamp(), stale, TRIES))
    # A pick whose game has started is not worth making any more.
    for r in con.execute("SELECT * FROM queue WHERE status = 'queued'").fetchall():
        b = json.loads(r["body"])
        if r["format"] == "pick" and b.get("kickoff") and b["kickoff"][:19] < intel.stamp():
            con.execute("UPDATE queue SET status = 'skipped', finished = ?, note = 'the game "
                        "started before it was made' WHERE id = ?", (intel.stamp(), r["id"]))
    row = con.execute("SELECT * FROM queue WHERE status = 'queued' ORDER BY id").fetchone()
    won = 0
    if row:
        won = con.execute("UPDATE queue SET status = 'claimed', claimed = ?, tries = tries + 1 "
                          "WHERE id = ? AND status = 'queued'",
                          (intel.stamp(), row["id"])).rowcount
    con.commit()
    return ({"id": row["id"], "format": row["format"], "subject": row["subject"],
             "tries": row["tries"] + 1, **json.loads(row["body"])} if row and won else None)


def finish(qid, ok, note="", asset_id=None, chars=0, con=None):
    """What became of a video that was taken. The voice it used is written to
    the ledger at what it actually used, not at the estimate."""
    con = con or db()
    row = con.execute("SELECT * FROM queue WHERE id = ?", (qid,)).fetchone()
    if not row or row["status"] not in ("claimed", "queued"):
        return "not waiting on that one"
    cfg = intel.config()["production"]
    dollars = chars / 1000 * cfg["voice_dollars_per_1000_chars"]
    again = not ok and row["tries"] < TRIES
    con.execute("UPDATE queue SET status = ?, finished = ?, note = ?, asset_id = ?, dollars = ? "
                "WHERE id = ?", ("done" if ok else "queued" if again else "failed",
                                 intel.stamp(), note[:300], asset_id, dollars, qid))
    if chars:
        research.charge(con, "voice", f"queue {qid} {row['format']}", dollars, f"{chars} characters")
    con.commit()
    return "done" if ok else "queued again" if again else "failed"


def waiting(con=None):
    con = con or db()
    return [dict(r) for r in con.execute(
        "SELECT id, day, format, subject, status, note, dollars, finished FROM queue "
        "ORDER BY id DESC LIMIT 40")]


# ----------------------------------------------------------- my machine

def local():
    """What my machine needs to know to render: the track and the voice."""
    f = intel.CACHE / "produce.json"
    return json.loads(f.read_text(encoding="utf-8-sig")) if f.exists() else None


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:40]


def steps(job, cfg):
    """The commands that make one video, and the folder it lands in."""
    py, here = sys.executable, Path(__file__).resolve().parent
    posts = intel.POSTS
    day, fmt = dt.date.today().isoformat(), job["format"]
    voice = ["--engine", cfg.get("engine", "eleven")]
    if cfg.get("music"):
        voice += ["--music", cfg["music"]]
    arms = ",".join(f"{k}={v}" for k, v in (job.get("arms") or {}).items()
                    if k in ("hook", "reveal", "length", "caption", "cta"))
    video = [py, str(here / "build_video.py")]
    q = f"q{job.get('id', 0)}"
    if fmt == "pick":
        name = f"{day}-auto-{q}-{slug(job['player'])}"
        home = job["game"].split(" at ")[-1]
        return posts / name, [
            [py, str(here / "build_posts.py"), "game", "--team", home, "--players",
             f"{job['player']}:{job['market']}", "--name", name],
            # The story video. It finds its own opening and reads the beat from produce.json.
            [py, str(here / "build_reel.py"), str(posts / name), "--player", job["player"]]]
    if fmt == "called" and job.get("player_id"):
        out = posts / f"{day}-auto-{q}-{fmt}"
        return out, [[py, str(here / "build_reel.py"), str(out), "--player", job["player"],
                      "--called", f"{job['market']}:{job['player_id']}"]]
    if fmt in ("called", "miss"):
        out = posts / f"{day}-auto-{q}-{fmt}"
        flag = "--called" if fmt == "called" else "--missed"
        who = f"{job['player']}:{job['market']}" + (f":{job['player_id']}"
                                                      if job.get("player_id") else "")
        return out, [video + [str(out), flag, who, "--since",
                              content.game_day(job["kickoff"])] + voice]
    if fmt == "best":
        name = f"{job['kickoff']}-auto-{q}-best"
        return posts / name, [
            [py, str(here / "build_posts.py"), "slate", "--date", job["kickoff"], "--to-hour",
             "24", "--name", name],
            video + [str(posts / name), "--best"] + voice]
    if fmt == "receipt":
        # The folder of posts made for that day is what a receipt is of.
        for f in sorted(posts.glob("*/posted.json")):
            picks = json.loads(f.read_text(encoding="utf-8")).get("picks") or []
            if picks and content.game_day(picks[0]["kickoff"]) == job["kickoff"]:
                return f.parent, [video + [str(f.parent), "--receipt"] + voice]
        return None, []
    out = posts / f"{day}-auto-{q}-{fmt}"
    title = job.get("title") or (job["subject"] if job.get("text") else job["subject"][:40])
    return out, [video + [str(out), "--card", fmt, "--say", job.get("text") or job["subject"],
                          "--title", title] + voice]


# Words the rules forbid. "lock" only as the betting word: a lock, the lock
# of the week. On its own it is also a quarterback's surname.
BANNED = re.compile(r"\b(?:an?|the|my|our|your|this|that|total|absolute) lock\b|"
                    r"\block of the\b|\bguaranteed\b|\bcan't lose\b|\bfree money\b|"
                    r"\bsure thing\b", re.I)


def check(folder, started):
    """Is what came out fit to post. Returns the video and what is wrong with it.

    The video is the one written since the job began. It used to be the one
    whose name was not there before, which a second try never has: it writes
    the same name again."""
    new = sorted((f for f in folder.glob("video-*.mp4") if f.stat().st_mtime >= started - 1),
                 key=lambda f: f.stat().st_mtime) if folder.exists() else []
    if not new:
        return None, ["no video was written"]
    mp4, wrong = new[-1], []
    secs = intel.seconds_of(mp4) or 0
    if not SHORTEST <= secs <= LONGEST:
        wrong.append(f"it runs {secs:.0f} seconds; the limits are {SHORTEST} to {LONGEST}")
    cap = mp4.with_name(mp4.stem + "-caption.txt")
    text = cap.read_text(encoding="utf-8") if cap.exists() else ""
    if intel.LEGAL not in text:
        wrong.append("the caption has no 21+ line")
    if "!" in text or re.search(r"\b(I|I'm|my)\b", text):
        wrong.append("the caption shouts or says I")
    said = mp4.with_suffix(".txt")
    script = said.read_text(encoding="utf-8") if said.exists() else ""
    if not script.strip():
        wrong.append("no script was kept beside it")
    for words in (script, text):
        why = intel.unfit(words)
        if why and why not in wrong:
            wrong.append(why)
    if BANNED.search(script + " " + text):
        wrong.append("it uses a word the rules forbid")
    return mp4, wrong


def spoken(folder, started, fmt, cfg):
    """How many characters of voice a job used, whether or not it ended well.
    From the scripts written since it began; and when it died before writing
    one, the usual figure for that kind of video, because the voice may
    already have been paid for and under-counting is the worse mistake."""
    if cfg.get("engine", "eleven") != "eleven":
        return 0
    done = [f for f in folder.glob("video-*.txt") if not f.stem.endswith("-caption")
            and f.stat().st_mtime >= started - 1] if folder and folder.exists() else []
    if done:
        return sum(len(f.read_text(encoding="utf-8")) for f in done)
    return content.CHARS.get(fmt, 700)


RENDER_LIMIT = 1800      # seconds for one command, then it is stopped and counted as a failure


def work(limit=None, run=subprocess.run, say=print):
    """Take from the queue until it is empty, the day's count is reached, or
    the hours for rendering are over. Only this renders: nothing that reads or
    reports ever calls it except the scheduled task."""
    cfg = local()
    if not intel.server() or not cfg:
        say("nothing to do: this needs marketing/.cache/server.json and produce.json")
        return 0
    state = intel.remote("GET", "config")
    if state["stop"] or not state["production"]["on"]:
        say("rendering is switched off")
        return 0
    hours = state["production"]["render_hours"]
    if not hours[0] <= dt.datetime.now().hour < hours[1]:
        say(f"outside the hours for rendering ({hours[0]}:00 to {hours[1]}:00)")
        return 0
    if cfg.get("engine", "eleven") not in state["production"]["voice_providers"]:
        say(f"the voice {cfg.get('engine')} is not one the config allows")
        return 0
    import post_outbox
    made = taken = 0
    # Never more jobs in one run than a day allows, whatever the queue says.
    most = max(1, int(state["production"]["max_videos_per_day"]) * TRIES)
    while (limit is None or made < limit) and taken < most:
        job = intel.remote("POST", "queue/take", {})["job"]
        if not job:
            break
        taken += 1
        folder, cmds = steps(job, cfg)
        if not cmds:
            intel.remote("POST", "queue/finish", {"id": job["id"], "ok": False,
                                                  "note": "nothing on this machine to make it from"})
            continue
        started = time.time()
        note, ok, voiced = "", True, False
        try:                                  # what the daily brief says about why this was made
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "why.txt").write_text(
                "; ".join(str(b) for b in (job.get("why") or [job.get("subject", "")]))
                + f" (ranked {job.get('score', 0):.2f})\n", encoding="utf-8")
        except (OSError, TypeError, ValueError):
            pass
        for cmd in cmds:
            voiced = voiced or "build_video.py" in " ".join(cmd) or "build_reel.py" in " ".join(cmd)
            try:
                got = run(cmd, capture_output=True, text=True, cwd=str(intel.ROOT),
                          timeout=RENDER_LIMIT)
            except subprocess.TimeoutExpired:
                ok, note = False, f"stopped after {RENDER_LIMIT // 60} minutes without finishing"
                break
            if got.returncode != 0:
                lines = (got.stderr or got.stdout or "").strip().splitlines()
                ok, note = False, (lines[-1] if lines else "it failed and said nothing")[:280]
                break
        mp4, aid = None, None
        if ok:
            mp4, wrong = check(folder, started)
            if wrong:
                ok, note = False, "; ".join(wrong)
                if mp4:
                    post_outbox.hold(mp4, note)
            else:
                con = intel.db()
                a = con.execute("SELECT id FROM assets WHERE path = ? ORDER BY made_at DESC",
                                (str(mp4),)).fetchone()
                con.close()
                aid, note = (a["id"] if a else None), mp4.name
        # What it cost is reported whether it worked or not.
        chars = spoken(folder, started, job["format"], cfg) if voiced else 0
        said = intel.remote("POST", "queue/finish", {"id": job["id"], "ok": ok, "note": note,
                                                     "asset_id": aid, "chars": chars})["said"]
        say(f"  {job['format']}: {job['subject'][:60]} -> {said}" + (f" ({note})" if note else ""))
        made += 1 if ok else 0
    if made:
        intel.push(quiet=True)
    say(f"{made} video(s) made and in the outbox")
    return made


# -------------------------------------------------------------------- tests

def selftest(tmp):
    con = db()
    con.commit()
    intel.configure("production.max_videos_per_day", 2)
    intel.configure("production.min_score", 0.3)
    content.plan(con, quiet=True, form=lambda pid, market: None, why={"x|recs": {"says": [
        "The Lions allow 7.2 catches a game, the most in the league."]}})
    said = fill(con)
    assert said.startswith("2 queued"), said
    assert fill(con).startswith("0 queued")                      # the same day again adds nothing
    first = take(con)
    assert first and con.execute("SELECT status FROM queue WHERE id = ?",
                                 (first["id"],)).fetchone()[0] == "claimed"
    # Taken and abandoned: back in the line, then failed the second time.
    old = intel.stamp(intel.now() - dt.timedelta(hours=CLAIM_HOURS + 1))
    con.execute("UPDATE queue SET claimed = ? WHERE id = ?", (old, first["id"]))
    con.commit()
    again = take(con)
    assert again["id"] == first["id"]
    con.execute("UPDATE queue SET claimed = ? WHERE id = ?", (old, first["id"]))
    con.commit()
    second = take(con)
    assert second["id"] != first["id"]
    assert con.execute("SELECT status FROM queue WHERE id = ?", (first["id"],)).fetchone()[0] == "failed"
    before = research.spent(con, "voice")
    assert finish(second["id"], True, "video.mp4", "a1", 700, con) == "done"
    assert research.spent(con, "voice") > before
    assert finish(second["id"], True, con=con) == "not waiting on that one"
    # The budget: nothing more is queued once the month is spent.
    con.execute("DELETE FROM queue")
    research.charge(con, "voice", "test", 999)
    assert "limit" in fill(con) and not take(con)
    con.execute("DELETE FROM spend WHERE what = 'test'")
    con.commit()
    # The stop switch empties nothing and hands out nothing.
    assert fill(con).startswith(("1 queued", "2 queued"))
    con.commit()
    intel.configure("stop", True)
    assert take(con) is None and fill(con) == "off"
    intel.configure("stop", False)
    # A started game is not rendered.
    con.execute("INSERT INTO queue (day, created, format, subject, body, dollars) VALUES "
                "(?, ?, 'pick', 'Late Pick', ?, 0.2)",
                (content.today(), intel.stamp(), json.dumps(
                    {"kickoff": intel.stamp(intel.now() - dt.timedelta(hours=1)), "player": "L"})))
    con.execute("UPDATE queue SET status = 'done' WHERE subject != 'Late Pick'")
    con.commit()
    assert take(con) is None
    assert con.execute("SELECT status FROM queue WHERE subject = 'Late Pick'").fetchone()[0] == "skipped"
    # The commands for each kind are whole.
    cfg = {"engine": "eleven", "music": "beat.mp3"}
    f, cmds = steps({"format": "pick", "player": "Test Player", "market": "recs",
                     "game": "Bears at Lions", "arms": {"hook": "number first"}}, cfg)
    assert len(cmds) == 2 and "Lions" in cmds[0] and cmds[1][1].endswith("build_reel.py")
    f, cmds = steps({"format": "called", "player": "T P", "market": "recs", "player_id": 9,
                     "kickoff": "2026-11-27T01:20:00"}, cfg)
    assert cmds[0][1].endswith("build_reel.py") and "recs:9" in cmds[0]
    f, cmds = steps({"format": "lesson", "subject": "What a tier is", "text": "Words."}, cfg)
    assert "--card" in cmds[0] and "Words." in cmds[0] and "beat.mp3" in cmds[0]
    f, cmds = steps({"format": "miss", "player": "T P", "market": "recs",
                     "kickoff": "2026-11-27T01:20:00"}, cfg)
    assert "--missed" in cmds[0] and "2026-11-26" in cmds[0]
    # Every job has a folder of its own.
    a = steps({"id": 7, "format": "lesson", "subject": "x", "text": "y"}, cfg)[0]
    b = steps({"id": 8, "format": "lesson", "subject": "x", "text": "y"}, cfg)[0]
    assert a != b and "q7" in a.name

    # Ten askers at once, three videos waiting: each video goes to one asker.
    import threading
    con.execute("DELETE FROM queue")
    for n in range(3):
        con.execute("INSERT INTO queue (day, created, format, subject, body, dollars) VALUES "
                    "(?, ?, 'lesson', ?, '{}', 0.1)", (content.today(), intel.stamp(), f"race {n}"))
    con.commit()
    got, errors = [], []

    def ask():
        try:
            c2 = db()
            job = take(c2)
            got.append(job["id"] if job else None)
            c2.close()
        except Exception as err:   # noqa: BLE001
            errors.append(err)
    threads = [threading.Thread(target=ask) for _ in range(10)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    won = [g for g in got if g]
    assert not errors and len(won) == 3 and len(set(won)) == 3, (got, errors)

    # The check on what was rendered.
    d = Path(tmp) / "q"
    d.mkdir(exist_ok=True)
    assert check(d, time.time())[1] == ["no video was written"]
    # A second try writes the same name again. It is still found.
    mp4 = d / "video-01-drew-lock.mp4"
    good = "Drew Lock, on Sunday. The book says 1.5 touchdown passes."
    for attempt in range(2):
        started = time.time()
        mp4.write_bytes(b"x")
        mp4.with_suffix(".txt").write_text(good, encoding="utf-8")
        mp4.with_name(mp4.stem + "-caption.txt").write_text(
            "Drew Lock under 1.5 touchdown passes.\n\n" + intel.LEGAL, encoding="utf-8")
        found, wrong = check(d, started)
        assert found == mp4, (attempt, found)
        # The file is not a real video, so its length is the only complaint:
        # his surname is not a banned word.
        assert not any("forbid" in w or "hit rate" in w for w in wrong), wrong
    assert BANNED.search("This one is a lock.") and BANNED.search("the lock of the week")
    assert BANNED.search("It is guaranteed.") and not BANNED.search(good)
    # What a failed job cost is still reported.
    assert spoken(d, started, "pick", cfg) == len(good)
    assert spoken(Path(tmp) / "nothing-here", started, "pick", cfg) == content.CHARS["pick"]
    assert spoken(d, started, "pick", {"engine": "kokoro"}) == 0
    # A rate needs what the prices needed, whichever rate it is.
    assert intel.unfit("This was one of our elite picks, and those have been right 58 percent "
                       "of the time this season.")
    assert intel.unfit("Touchdown picks we rate at 60 or better have come in 65 percent of "
                       "the time, on 231 picks over two seasons.")
    assert not intel.unfit("Our elite picks have been right 58.1 percent of the time this "
                           "season, on 370 picks, and their prices needed 59.1.")
    assert not intel.unfit("He gets 24 percent of the targets. We gave this one a 62 percent chance.")

    # A render that hangs is stopped, counted as a failure, and paid for.
    calls = []

    def hang(cmd, **kw):
        calls.append(kw.get("timeout"))
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
    sent = []
    real_remote, real_server, real_local = intel.remote, intel.server, globals()["local"]
    jobs = [{"id": 1, "format": "lesson", "subject": "x", "text": "y"}]

    def fake_remote(method, path, body=None, **k):
        if path == "config":
            return dict(intel.config(), production=dict(intel.config()["production"],
                                                        render_hours=[0, 24]))
        if path == "queue/take":
            return {"job": jobs.pop() if jobs else None}
        sent.append(body)
        return {"said": "failed"}
    intel.remote, intel.server = fake_remote, lambda: {"api": "x", "key": "y"}
    globals()["local"] = lambda: cfg
    try:
        assert work(run=hang, say=lambda *a: None) == 0
    finally:
        intel.remote, intel.server = real_remote, real_server
        globals()["local"] = real_local
    assert calls == [RENDER_LIMIT] and sent[0]["ok"] is False
    assert "without finishing" in sent[0]["note"] and sent[0]["chars"] == content.CHARS["lesson"]
    con.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["fill", "work", "queue", "selftest"])
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    if a.cmd == "fill":
        print(fill())
    elif a.cmd == "work":
        work(a.limit)
    elif a.cmd == "queue":
        rows = intel.remote("GET", "queue")["rows"] if intel.server() else waiting()
        for r in rows:
            print(f"{r['id']:>4} {r['day']} {r['status']:<8} {r['format']:<8} "
                  f"{r['subject'][:60]}  {r['note'] or ''}")
    else:
        intel.selftest()


if __name__ == "__main__":
    sys.modules.setdefault("marketing_produce", sys.modules["__main__"])
    main()
