"""Reading the market, on a schedule, with a spending limit.

The trends in marketing_content.py are counts: who was added in fantasy
leagues, who was looked up. This is the part that reads. Once a day a cheap
model looks at those counts beside the board and says which subjects have an
angle worth a video. Once a week a stronger model searches the public web for
what is being published about short sports video and what other accounts in
this corner are doing, and writes down what it finds as findings with their
sources.

    python scripts/marketing_research.py daily
    python scripts/marketing_research.py weekly
    python scripts/marketing_research.py spend      what it has cost
    python scripts/marketing_research.py selftest

It runs on the server from marketing_run.py and needs ANTHROPIC_API_KEY in the
API container's environment. Without a key it does nothing and says so.

Three guards, because a model will happily make things up:

Every weekly finding must cite a page the search actually returned in that
same run. One that cites anything else is thrown away.

What it finds goes in the `external` drawer. Nothing it writes can become a
rule, change a default or reach `validated`: only a measured experiment on
this account does that.

It is told what it cannot know. No account's retention, reach or conversion
is public, so a finding that claims one is dropped by the same citation rule.

Money: every call is priced from the tokens it used and written to the spend
ledger, and a call that would take the day or the month past its limit is not
made.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys

import marketing_content as content
import marketing_intel as intel
import marketing_strategy as strategy

# Dollars per million tokens, in and out. Used only to keep the ledger: the
# bill itself is Anthropic's.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00),
          "claude-opus-5-5": (4.00, 20.00)}
SEARCH_PRICE = 0.01           # a search, roughly
FORMATS = ("pick", "called", "miss", "receipt", "best", "stat", "lesson", "product", "versus",
           "compare", "weekly", "model")

WHO = (
    "PriorLine (priorline.io) publishes NFL player-prop projections and grades every pick in "
    "public, at the line it posted, win or lose. It posts short vertical videos on Instagram "
    "by hand. Its rules: no sportsbook or affiliate links, no claim of profit, no words like "
    "lock or guaranteed, a 21+ and helpline line on every post, and the number that argues "
    "against a pick is always said. It has about ten followers, so its own numbers say almost "
    "nothing yet and it has to learn from what is public."
)

DAILY = WHO + """

Below is what is known this morning: the picks on today's board, who fantasy players are
adding and dropping, who is being looked up, and the headlines. Choose at most five
subjects where there is a real reason a football fan would stop for a video today, and
say the reason in one plain sentence. Use only what is below. Do not invent an injury, a
quote, a statistic or a result. If nothing stands out, return an empty list.

Reply with a JSON array and nothing else. Each item:
{"subject": the player's full name exactly as written below, or a team name,
 "angle": one sentence, the reason today,
 "format": one of """ + ", ".join(FORMATS) + """}"""

WEEKLY = WHO + """

You are doing this week's reading of the public web for PriorLine. Search, read, and
report what you can support. The standing questions:

{questions}

Already on file, so do not repeat these:
{known}

What you may and may not claim:
- Public things only: what an account posts, how it presents itself, published studies,
  platform announcements, public like and comment counts where a page shows them.
- Nobody's watch time, reach, retention or conversion is public. Never state one for
  another account, and never estimate one.
- A vendor's blog is a vendor's blog. Say so in the limits.
- If a search finds nothing solid on a question, say nothing about it.

Report between three and ten findings as a JSON array inside a ```json block, and
nothing after it. Each finding:
{{"statement": one or two sentences, the finding itself, specific,
  "area": one of {areas},
  "source": who published it,
  "url": the exact address of a page your search returned,
  "evidence": what the page actually shows,
  "limitations": why it might not hold for an account like this one,
  "relevance": what it means for PriorLine,
  "confidence": "low", "medium" or "high", with a few words of why,
  "hypothesis": something PriorLine could test on its own posts,
  "format": the one video format it bears on, from {formats}, or null,
  "direction": 1 if it argues for making more of that format, -1 for fewer, 0 if neither}}"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS spend (
    at TEXT, kind TEXT, what TEXT, dollars REAL, detail TEXT);
"""


def db():
    con = content.db()
    have = {r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "spend" not in have:
        con.executescript(SCHEMA)
    return con


def spent(con, kind, days=None, month=False):
    """Dollars written to the ledger for one kind of spending, today or this month."""
    now = intel.now()
    since = now.strftime("%Y-%m-01") if month else now.strftime("%Y-%m-%d")
    return con.execute("SELECT COALESCE(SUM(dollars), 0) s FROM spend WHERE kind = ? AND at >= ?",
                       (kind, since)).fetchone()["s"]


def room(con, kind, cost, cfg):
    """Whether one more spend of this size fits under both limits. Returns
    None when it does, and the reason when it does not."""
    day, month = spent(con, kind), spent(con, kind, month=True)
    if day + cost > cfg["max_spend_per_day"]:
        return f"today's limit (${cfg['max_spend_per_day']:.2f}) is used: ${day:.2f} spent"
    if month + cost > cfg["max_spend_per_month"]:
        return f"this month's limit (${cfg['max_spend_per_month']:.2f}) is used: ${month:.2f} spent"
    return None


def charge(con, kind, what, dollars, detail=""):
    con.execute("INSERT INTO spend (at, kind, what, dollars, detail) VALUES (?, ?, ?, ?, ?)",
                (intel.stamp(), kind, what, round(dollars, 5), detail))
    con.commit()


def price(model, usage, searches=0):
    """What a call cost, from the tokens it reports."""
    tin, tout = PRICES.get(model, PRICES["claude-opus-5-5"])
    got = lambda k: getattr(usage, k, 0) or 0                      # noqa: E731
    cost = (got("input_tokens") + 1.25 * got("cache_creation_input_tokens")
            + 0.1 * got("cache_read_input_tokens")) * tin / 1e6
    return cost + got("output_tokens") * tout / 1e6 + searches * SEARCH_PRICE


def client():
    """The Anthropic client, or None with the reason. A missing key or a
    missing package is a thing to report, not a crash."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None, "no ANTHROPIC_API_KEY in the environment"
    try:
        import anthropic
    except ImportError:
        return None, "the anthropic package is not installed"
    return anthropic.Anthropic(), None


def text_of(message):
    return "".join(b.text for b in message.content if b.type == "text")


def parse(text):
    """The JSON array in a reply, or an empty list. Never raises."""
    m = re.search(r"```json\s*(.*?)```", text, re.S) or re.search(r"(\[.*\])", text, re.S)
    try:
        got = json.loads(m.group(1)) if m else []
    except ValueError:
        return []
    return [g for g in got if isinstance(g, dict)] if isinstance(got, list) else []


# ------------------------------------------------------------------- daily

def morning(con):
    """Everything the daily read is given, as plain lines."""
    day = con.execute("SELECT MAX(day) d FROM trends").fetchone()["d"]
    lines = ["BOARD (elite and strong picks not yet played):"]
    for r in con.execute("SELECT * FROM board WHERE hit IS NULL AND kickoff > ? ORDER BY kickoff",
                         (intel.stamp(),)):
        lines.append(f"- {r['player']}: {r['side']} {r['line']:g} {r['market']}, {r['tier']}, "
                     f"{r['game']}")
    for source, title in (("sleeper adds", "ADDED IN FANTASY LEAGUES"),
                          ("sleeper drops", "DROPPED"), ("looked up", "LOOKED UP"),
                          ("headline", "HEADLINES")):
        rows = con.execute("SELECT * FROM trends WHERE day = ? AND source = ? ORDER BY value DESC "
                           "LIMIT 25", (day, source)).fetchall()
        if rows:
            lines.append(f"\n{title}:")
            lines += [f"- {r['subject']}" + (f" ({r['note']})" if source != "headline" else "")
                      for r in rows]
    return "\n".join(lines)


def daily(con=None, make=None):
    """The cheap read each morning. What it picks out is kept beside the
    trend counts, where the content plan already looks."""
    con = con or db()
    cfg = intel.config()["research"]
    if not cfg["on"] or intel.config()["stop"]:
        return "off"
    api, why = (make, None) if make else client()
    if api is None:
        return f"skipped: {why}"
    model = cfg["daily_model"]
    no = room(con, "research", 0.02, cfg)
    if no:
        return f"skipped: {no}"
    msg = api.messages.create(
        model=model, max_tokens=2000, output_config={"effort": "low"},
        system=DAILY, messages=[{"role": "user", "content": morning(con)}])
    cost = price(model, msg.usage)
    charge(con, "research", "daily", cost, model)
    if msg.stop_reason == "refusal":
        return "the model declined; nothing kept"
    names = {r["player"] for r in con.execute("SELECT DISTINCT player FROM board")}
    kept = 0
    for a in parse(text_of(msg))[:5]:
        subject, angle = str(a.get("subject", "")).strip(), str(a.get("angle", "")).strip()
        # Only a name that is really on the board or in the trend rows. A
        # subject it made up has nothing behind it.
        known = subject in names or con.execute(
            "SELECT 1 FROM trends WHERE subject = ? LIMIT 1", (subject,)).fetchone()
        if subject and angle and known:
            con.execute("INSERT OR REPLACE INTO trends (day, source, subject, value, note) "
                        "VALUES (?, 'angle', ?, 1, ?)", (content.today(), subject, angle[:240]))
            kept += 1
    con.commit()
    return f"{kept} angle(s) kept, ${cost:.4f}"


# ------------------------------------------------------------------ weekly

def returned_urls(message):
    """Every address the search handed back in this run."""
    out = set()
    for b in message.content:
        if b.type == "web_search_tool_result" and isinstance(b.content, list):
            out |= {getattr(r, "url", None) for r in b.content}
    return {u.rstrip("/") for u in out if u}


def weekly(con=None, make=None):
    """The week's reading. Searches, then keeps only what it can point at."""
    con = con or db()
    cfg = intel.config()["research"]
    if not cfg["on"] or intel.config()["stop"]:
        return "off"
    api, why = (make, None) if make else client()
    if api is None:
        return f"skipped: {why}"
    model, searches = cfg["weekly_model"], int(cfg["weekly_searches"])
    # The most it could cost: priced before it is spent.
    worst = 0.6 + searches * SEARCH_PRICE
    no = room(con, "research", worst, cfg)
    if no:
        return f"skipped: {no}"
    known = [r["statement"][:140] for r in con.execute(
        "SELECT statement FROM findings WHERE category = 'external' ORDER BY id DESC LIMIT 40")]
    system = WEEKLY.format(
        questions="\n".join(f"- {a}: {q}" for a, q in strategy.QUESTIONS.items()),
        known="\n".join(f"- {k}" for k in known) or "- nothing yet",
        areas=", ".join(strategy.AREAS), formats=", ".join(FORMATS))
    messages = [{"role": "user", "content": "Do this week's reading and report."}]
    urls, cost, msg = set(), 0.0, None
    for _ in range(4):
        # Opus-tier models can decline a request outright. The fallback lets
        # the API hand the same request to another model inside this call.
        msg = api.beta.messages.create(
            model=model, max_tokens=16000, system=system, messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            tools=[{"type": "web_search_20260209", "name": "web_search",
                    "max_uses": searches}])
        used = getattr(getattr(msg.usage, "server_tool_use", None), "web_search_requests", 0) or 0
        cost += price(model, msg.usage, used)
        urls |= returned_urls(msg)
        if msg.stop_reason != "pause_turn":
            break
        # A long search turn can stop part way. Sent back as it is, it carries on.
        messages.append({"role": "assistant", "content": msg.content})
    charge(con, "research", "weekly", cost, f"{model}, {len(urls)} pages returned")
    if msg.stop_reason == "refusal":
        return f"the model declined; nothing kept, ${cost:.2f}"
    kept = dropped = 0
    for f in parse(text_of(msg))[:10]:
        url = str(f.get("url") or "").rstrip("/")
        need = ("statement", "source", "evidence", "limitations", "relevance", "confidence")
        if url not in urls or not all(str(f.get(k) or "").strip() for k in need):
            dropped += 1
            continue
        fmt = f.get("format") if f.get("format") in FORMATS else None
        try:
            way = max(-1, min(1, int(f.get("direction") or 0)))
        except (TypeError, ValueError):
            way = 0
        area = f.get("area") if f.get("area") in strategy.AREAS else "method"
        strategy.learn(con, str(f["statement"])[:600], "external", area,
                       source=str(f["source"])[:200], url=url, evidence=str(f["evidence"])[:800],
                       limitations=str(f["limitations"])[:600],
                       relevance=str(f["relevance"])[:600],
                       confidence=str(f["confidence"])[:120],
                       hypothesis=str(f.get("hypothesis") or "")[:400] or None,
                       applies=json.dumps({"format": fmt, "direction": way}) if fmt and way
                       else None)
        kept += 1
    con.commit()
    strategy.export(con)
    return (f"{kept} finding(s) kept, {dropped} dropped for citing a page the search did not "
            f"return or leaving a field empty, ${cost:.2f}")


# -------------------------------------------------------------------- tests

class _Block:
    def __init__(self, **k):
        self.__dict__.update(k)


class _Fake:
    """Stands in for the API: answers with what it was built with and counts
    how often it was asked."""

    def __init__(self, text, urls=(), stop="end_turn"):
        self.text, self.urls, self.stop, self.calls = text, urls, stop, 0
        self.messages = self.beta = self
        self.last = None

    def create(self, **kw):
        self.calls += 1
        self.last = kw
        blocks = [_Block(type="web_search_tool_result",
                         content=[_Block(url=u) for u in self.urls]),
                  _Block(type="text", text=self.text)]
        return _Block(content=blocks, stop_reason=self.stop,
                      usage=_Block(input_tokens=20000, output_tokens=3000,
                                   server_tool_use=_Block(web_search_requests=4)))


def selftest(tmp):
    con = db()
    cfg = intel.config()
    assert cfg["research"]["on"] and not cfg["stop"]
    assert abs(price("claude-haiku-5-5", _Block(input_tokens=1e6, output_tokens=1e6)) - 0.60) < 1e-9
    assert parse('x ```json\n[{"a": 1}, 3]\n``` y') == [{"a": 1}] and parse("no") == []
    # Daily: a made-up name is not kept, a real one is.
    con.execute("INSERT OR REPLACE INTO board (player_id, player, market, side, line, tier, "
                "kickoff, game, star, seen) VALUES (77, 'Real Player', 'recs', 'over', 4.5, "
                "'elite', ?, 'A at B', 100, ?)",
                (intel.stamp(intel.now() + dt.timedelta(hours=9)), content.today()))
    con.commit()
    fake = _Fake(json.dumps([{"subject": "Real Player", "angle": "Back from injury today.",
                              "format": "pick"},
                             {"subject": "Invented Man", "angle": "x", "format": "pick"}]))
    said = daily(con, fake)
    assert said.startswith("1 angle"), said
    assert fake.last["model"] == cfg["research"]["daily_model"]
    assert content.heat(con, "Real Player")[0] > 0
    assert "Back from injury" in " ".join(content.heat(con, "Real Player")[1])
    # Weekly: only a finding that cites a returned page survives.
    good = {"statement": "Receipts are shared more than picks on accounts that grade in public.",
            "area": "formats", "source": "A study", "url": "https://example.org/study",
            "evidence": "Counted public shares.", "limitations": "Large accounts.",
            "relevance": "More receipts.", "confidence": "low: one source",
            "hypothesis": "Receipts draw more shares per reach.", "format": "receipt",
            "direction": 1}
    bad = dict(good, statement="Made up.", url="https://nowhere.example/invented")
    fake = _Fake("Here.\n```json\n" + json.dumps([good, bad]) + "\n```",
                 urls=["https://example.org/study/"])
    before = spent(con, "research")
    said = weekly(con, fake)
    assert said.startswith("1 finding(s) kept, 1 dropped"), said
    assert fake.last["tools"][0]["type"] == "web_search_20260209"
    row = con.execute("SELECT * FROM findings WHERE statement LIKE 'Receipts are shared%'").fetchone()
    assert row["category"] == "external" and json.loads(row["applies"])["format"] == "receipt"
    assert not con.execute("SELECT 1 FROM findings WHERE statement = 'Made up.'").fetchone()
    assert spent(con, "research") > before
    # The finding moves the ranking, a little, and says so.
    c = [{"format": "receipt", "subject": "s", "player": None, "market": None, "tier": None,
          "star": 0, "game": None, "kickoff": None, "timeliness": 0.5, "credibility": 1.0,
          "objective": "o"}]
    got = content.score(con, c)[0]
    assert got["evidence"] > 0 and "outside source" in got["rationale"], got
    # Out of money: no call is made.
    charge(con, "research", "test", 999, "to use up the month")
    fake = _Fake("[]")
    assert daily(con, fake).startswith("skipped") and weekly(con, fake).startswith("skipped")
    assert fake.calls == 0
    con.execute("DELETE FROM spend WHERE what = 'test'")
    # The stop switch.
    con.commit()
    intel.configure("stop", True)
    assert daily(con, _Fake("[]")) == "off"
    intel.configure("stop", False)
    con.commit()
    con.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["daily", "weekly", "spend", "selftest"])
    a = ap.parse_args()
    con = db()
    if a.cmd == "daily":
        print(daily(con))
    elif a.cmd == "weekly":
        print(weekly(con))
    elif a.cmd == "spend":
        for kind in ("research", "voice"):
            print(f"{kind:<9} today ${spent(con, kind):.2f}   this month "
                  f"${spent(con, kind, month=True):.2f}")
    else:
        intel.selftest()


if __name__ == "__main__":
    sys.modules.setdefault("marketing_research", sys.modules["__main__"])
    main()
