"""The marketing's own clock. Run once an hour, on the server.

    python scripts/marketing_run.py            whatever is due
    python scripts/marketing_run.py --all      everything, now
    python scripts/marketing_run.py --status   what ran and how it went

Each hour it reads Instagram and rewrites the dashboard. Once a day it looks
at who is being talked about, remembers the board and grades yesterday's,
ranks what could be made, and copies the record. Once a week it writes the
report.

Run twice at once, the second does nothing: the first holds a lock for as
long as it works. Stopped half way, the next run finishes what was missed,
because each piece is marked done only when it is done. A piece that fails
is written down and does not stop the pieces after it.
"""

from __future__ import annotations

import datetime as dt
import sys

import marketing_content as content
import marketing_intel as intel
import marketing_strategy as strategy

# A piece, and how many hours must pass before it runs again.
DUE = {"collect": 0, "dashboard": 0, "board": 20, "trends": 20, "plan": 20, "backup": 20,
       "report": 24 * 6.5}


def due(con, name, everything):
    if everything or DUE[name] == 0:
        return True
    last = con.execute("SELECT MAX(ended) m FROM jobs WHERE name = ? AND ok = 1",
                       (name,)).fetchone()["m"]
    if not last:
        return True
    return (intel.now() - dt.datetime.fromisoformat(last)).total_seconds() / 3600 >= DUE[name]


def lock():
    """Held for the whole run. None means another run has it."""
    f = open(intel.CACHE / "run.lock", "w")   # noqa: SIM115
    try:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:
        pass                                   # Windows: nothing to overlap with
    except OSError:
        f.close()
        return None
    return f


def collect():
    intel.auto_renew(quiet=True)
    notes = intel.collect(quiet=True)
    con = intel.db()
    state = intel.noted(con, "api")
    con.close()
    if state != "ok":
        raise RuntimeError(state)
    return f"read; {len(notes)} thing(s) need me" if notes else "read"


def board():
    con = content.db()
    return f"{content.remember(con)} picks remembered, {content.grade(con)} graded"


def trends():
    got = content.trends(content.db(), quiet=True)
    if not got:
        raise RuntimeError("no trend source answered")
    return ", ".join(f"{n} {s}" for s, n in got.items())


def plan():
    return f"{len(content.plan(content.db(), quiet=True))} chosen"


def report():
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        return str(strategy.report().name)


def dashboard():
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        return str(strategy.dashboard().name)


def backup():
    return str(intel.backup(quiet=True).name)


STEPS = [("collect", collect), ("board", board), ("trends", trends), ("plan", plan),
         ("report", report), ("backup", backup), ("dashboard", dashboard)]


def status():
    con = intel.db()
    for name, _ in STEPS:
        r = con.execute("SELECT * FROM jobs WHERE name = ? ORDER BY id DESC", (name,)).fetchone()
        if not r:
            print(f"{name:<10} never run")
            continue
        print(f"{name:<10} {'ok    ' if r['ok'] else 'FAILED'} {r['ended'] or 'running'}  "
              f"{r['note'] or ''}")


def main():
    if "--status" in sys.argv:
        return status()
    intel.CACHE.mkdir(parents=True, exist_ok=True)
    held = lock()
    if held is None:
        print("another marketing run is still going; this one does nothing")
        return 0
    everything = "--all" in sys.argv
    failed = []
    for name, fn in STEPS:
        con = intel.db()
        go = due(con, name, everything)
        con.close()
        if not go:
            continue
        got = intel.job(name)(fn)()
        con = intel.db()
        ok = con.execute("SELECT ok, note FROM jobs WHERE name = ? ORDER BY id DESC",
                         (name,)).fetchone()
        con.close()
        print(f"[{intel.stamp()}] {name}: {'ok' if ok['ok'] else 'FAILED'} {ok['note'] or got or ''}")
        if not ok["ok"]:
            failed.append(name)
    # Reading Instagram failing once is weather. Failing for six hours running
    # is a dead token or a changed API, and that is worth being woken for,
    # once, not every hour after.
    con = intel.db()
    streak = int(intel.noted(con, "collect_failures") or 0)
    streak = streak + 1 if "collect" in failed else 0
    intel.note(con, "collect_failures", streak)
    con.commit()
    con.close()
    held.close()
    return 1 if streak == 6 else 0


if __name__ == "__main__":
    sys.exit(main())
