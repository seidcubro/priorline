"""Grade the rules the board runs on, one by one, on what they have published.

Every rule that changes which side a pick is on, or whether it is ranked, was
chosen on a backtest. A backtest is the past priced at the best number any
book showed. This is the present: for each rule, the picks it actually touched
since the day it went live, graded, beside the picks it left alone.

    against_number   recs, rec_yds, rush_yds, rush_att since 22 November 2026.
                     The side comes from the corrected chance and sits on the
                     other side of the line from our number. Backtest: these
                     were right 53.6% of the time against 46.4% on the
                     median's side, on 1,539 props.
    off_form         pass_yds since 22 November 2026. The line is on the other
                     side of the quarterback's recent games from our pick, so
                     the pick is published as small and not ranked. Backtest:
                     these were a coin, and the ones the line agreed with were
                     right 56.1% on 494.
    under_even       a pick the corrected chance puts at even or worse.

A rule earns its place if its marked picks do what the backtest said: an
against_number pick should be right more often than not, and an off_form pick
should be right less often than an unmarked passing yards pick. With a few
dozen picks a week neither can be read for a month, so each row carries its
count and anything under MIN_PICKS says so and gives no rate.

Read-only. Prints; writes nothing.

Env: RULES_SINCE (default 2026-11-22), MIN_PICKS (default 40).
"""

import os

import numpy as np
import pandas as pd
import stats_ci as S
from sqlalchemy import create_engine, text

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://{u}:{p}@{h}:{port}/{db}".format(
        u=os.getenv("POSTGRES_USER", "app"),
        p=os.getenv("POSTGRES_PASSWORD", "app"),
        h=os.getenv("POSTGRES_HOST", "postgres"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        db=os.getenv("POSTGRES_DB", "app"),
    ),
)
SINCE = os.getenv("RULES_SINCE", "2026-11-22")
MIN_PICKS = int(os.getenv("MIN_PICKS", "40"))

SQL = """
SELECT r.market_code,
       COALESCE(h.notes, 'unmarked') AS mark,
       COUNT(*) AS picks,
       AVG(CASE WHEN r.hit THEN 1.0 ELSE 0 END) AS right_rate,
       AVG(CASE WHEN r.price_american > 0 THEN 100.0 / (r.price_american + 100.0)
                WHEN r.price_american < 0 THEN -r.price_american / (-r.price_american + 100.0)
           END) AS needed
FROM prop_edge_results r
JOIN prop_edges_history h ON h.id = r.edge_id
WHERE r.hit IS NOT NULL
  AND r.source = 'live'
  AND r.game_date >= :since
GROUP BY 1, 2
ORDER BY 1, 2
"""


def main():
    engine = create_engine(DATABASE_URL)
    with engine.connect() as conn:
        d = pd.read_sql(text(SQL), conn, params={"since": SINCE})
    print(f"Rules graded on live picks since {SINCE}")
    if d.empty:
        print("  nothing graded yet")
        qb_rush_unders(engine)
        return
    print(f"  {'market':<18}{'mark':<16}{'picks':>6}{'right':>9}{'needed':>9}")
    for r in d.itertuples(index=False):
        if r.picks < MIN_PICKS:
            tail = f"{'':>9}{'':>9}  under {MIN_PICKS}, too few to read"
        else:
            need = f"{r.needed:.1%}" if pd.notna(r.needed) else "n/a"
            tail = f"{r.right_rate:>9.1%}{need:>9}"
        print(f"  {r.market_code:<18}{r.mark:<16}{int(r.picks):>6}{tail}")
    allm = d.groupby("mark").apply(
        lambda g: pd.Series({
            "picks": g["picks"].sum(),
            "right": (g["right_rate"] * g["picks"]).sum() / g["picks"].sum()}),
        include_groups=False)
    print("  every market together")
    for mark, r in allm.iterrows():
        rate = f"{r['right']:.1%}" if r["picks"] >= MIN_PICKS else "too few"
        print(f"  {'':<18}{mark:<16}{int(r['picks']):>6}{rate:>9}")
    qb_rush_unders(engine)
    sure_pass_tds(engine)
    shadow_carries(engine)
    short_line_unders(engine)


QB_SQL = """
SELECT r.game_date, h.player_name, h.market_code, h.line, r.hit, r.price_american,
       h.edge_tier
FROM prop_edge_results r
JOIN prop_edges_history h ON h.id = r.edge_id
WHERE r.hit IS NOT NULL
  AND r.source = 'live'
  AND r.game_date >= :since
  AND h.recommended_side = 'under'
  AND ((h.market_code = 'rush_att' AND h.line > 5.5)
       OR (h.market_code = 'rush_yds' AND h.line > 25.5))
  AND h.player_name IN (SELECT name FROM players WHERE position = 'QB')
ORDER BY r.game_date, h.player_name, h.market_code
"""


TD_SQL = """
SELECT COUNT(*) AS picks,
       AVG(CASE WHEN r.hit THEN 1.0 ELSE 0 END) AS right_rate,
       AVG(CASE WHEN r.price_american > 0 THEN 100.0 / (r.price_american + 100.0)
                WHEN r.price_american < 0 THEN -r.price_american / (-r.price_american + 100.0)
           END) AS needed
FROM prop_edge_results r
WHERE r.hit IS NOT NULL AND r.source = 'live' AND r.game_date >= :since
  AND r.market_code = 'pass_td' AND r.win_prob >= 0.60
"""


SHADOW_SQL = """
SELECT s.side, s.board_side, s.gap, s.line, r.actual
FROM shadow_numbers s
JOIN LATERAL (
    SELECT actual FROM prop_edge_results r
    WHERE r.player_id = s.player_id AND r.market_code = s.market_code
      AND r.game_date BETWEEN s.game_date - 1 AND s.game_date + 1
      AND r.actual IS NOT NULL
    ORDER BY r.game_date LIMIT 1) r ON TRUE
WHERE s.model = 'football_v1' AND s.market_code = 'rush_att'
"""


def shadow_carries(engine):
    """The football model's carries number, never published, graded against
    the line beside the board's own side on the same props."""
    try:
        with engine.connect() as conn:
            s = pd.read_sql(text(SHADOW_SQL), conn)
    except Exception:
        print("  carries in shadow (football model): nothing written yet")
        return
    s = s[s["actual"].astype(float) != s["line"].astype(float)]
    if len(s) < MIN_PICKS:
        print(f"  carries in shadow (football model): {len(s)} graded, under {MIN_PICKS}, "
              "too few to read (backtest: 52.2% on 946, 55.4% on the 40% furthest from "
              "the line)")
        return
    went_over = s["actual"].astype(float) > s["line"].astype(float)
    mine = (s["side"] == "over") == went_over
    board = (s["board_side"] == "over") == went_over
    far = s["gap"].abs() >= s["gap"].abs().quantile(0.6)
    print(f"  carries in shadow (football model): {len(s)} graded, its side right "
          f"{mine.mean():.1%}, the board's side on the same props {board.mean():.1%}; "
          f"its 40% furthest from the line {mine[far].mean():.1%} on {int(far.sum())} "
          "(backtest: 52.2%, and 55.4% furthest from the line)")


WATCHED = (("line_out_v1", "carries unders behind a short line",
            "59.1% on 303, needed 52.6%"),
           ("line_and_secondary_v1", "carries unders, short line and opponent short at "
            "defensive back", "64.1% on 131, needed 52.6%"),
           ("new_qb_recs_v1", "catches unders with a different quarterback than last week",
            "56.7% on 372, needed 52.5%"))


def short_line_unders(engine):
    """The unders line_health.py writes, each graded on its own."""
    for model, label, backtest in WATCHED:
        sql = SHADOW_SQL.replace("football_v1", model).replace(
            "AND s.market_code = 'rush_att'", "")
        try:
            with engine.connect() as conn:
                s = pd.read_sql(text(sql), conn)
        except Exception:
            print(f"  {label}: nothing written yet")
            continue
        s = s[s["actual"].astype(float) != s["line"].astype(float)]
        if len(s) < MIN_PICKS:
            print(f"  {label}: {len(s)} graded, under {MIN_PICKS}, too few to read "
                  f"(backtest: {backtest})")
            continue
        right = s["actual"].astype(float) < s["line"].astype(float)
        board = (s["board_side"] == "under") == right
        print(f"  {label}: {len(s)} graded, right {right.mean():.1%}, the board's own side "
              f"on the same props {board.mean():.1%} (backtest: {backtest})")


def sure_pass_tds(engine):
    """Passing touchdown picks at a 60% chance or better, lifted to elite on
    27 November 2026 on 65% right across 231 picks in two seasons."""
    since = os.getenv("PASS_TD_SINCE", "2026-11-27")
    try:
        with engine.connect() as conn:
            r = pd.read_sql(text(TD_SQL), conn, params={"since": since}).iloc[0]
    except Exception as exc:
        print(f"  passing touchdown picks at 60% or better: could not be read ({exc})")
        return
    n = int(r["picks"] or 0)
    if n < MIN_PICKS:
        print(f"  passing touchdown picks at 60% or better since {since}: {n} graded, "
              f"under {MIN_PICKS}, too few to read (backtest: 65% on 231)")
    else:
        print(f"  passing touchdown picks at 60% or better since {since}: {n} graded, "
              f"right {r['right_rate']:.1%}, needed {r['needed']:.1%} (backtest: 65% on 231)")


def needed_at(price):
    """The share of the time a pick has to be right to break even at a price."""
    price = float(price)
    return 100.0 / (price + 100.0) if price > 0 else -price / (-price + 100.0)


def units_at(price, hit):
    """What one unit staked returned at a price."""
    price = float(price)
    return (price / 100.0 if price > 0 else 100.0 / -price) if hit else -1.0


def qb_rush_unders(engine):
    """The high-line quarterback rushing under, which the board lifts to elite.

    It went live on 27 November 2026. Everything before that date is the data
    the rule was found on: the lines it uses (5.5 carries, 25.5 yards) were
    chosen looking at those games, after a good many other rules had been
    tried and dropped, so its record there flatters it by an amount nobody can
    measure. Only what it has done since counts as evidence, and it is kept
    on its own line here so it cannot hide inside a tier.

    Said with it every time: how many picks, how far the rate is from what
    the prices needed and how sure that is, what a unit a pick returned, and
    how much of it is one or two quarterbacks.
    """
    since = os.getenv("QB_RUSH_SINCE", "2026-11-27")
    try:
        with engine.connect() as conn:
            d = pd.read_sql(text(QB_SQL), conn, params={"since": since})
    except Exception as exc:
        print(f"  high-line quarterback rushing unders: could not be read ({exc})")
        return
    d = d[d["price_american"].notna()].reset_index(drop=True)
    n = len(d)
    head = f"  high-line quarterback rushing unders since {since}: {n} graded"
    if n == 0:
        print(f"{head}. Found on 43 picks at 65.1% against 52.4% needed, which is "
              "the data it was chosen on and not a record.")
        return
    hit = d["hit"].astype(float).to_numpy()
    need = d["price_american"].map(needed_at).to_numpy()
    units = np.array([units_at(p, h) for p, h in zip(d["price_american"], d["hit"])])
    top = d["player_name"].value_counts()
    who = ", ".join(f"{name} {count}" for name, count in top.head(3).items())
    print(f"{head}, {int(hit.sum())} right")
    print(f"    by quarterback: {who}; {len(top)} quarterbacks in all, the busiest "
          f"{top.iloc[0] / n:.0%} of the picks")
    print(f"    by market: " + ", ".join(
        f"{m} {int(g['hit'].sum())} of {len(g)}" for m, g in d.groupby("market_code")))
    print(f"    at the posted prices: {units.sum():+.2f} units on {n} one-unit picks")
    if n < MIN_PICKS:
        print(f"    under {MIN_PICKS} picks: too few for a rate. Nothing to conclude yet.")
        return
    weeks = pd.to_datetime(d["game_date"]).dt.strftime("%G-%V").to_numpy()
    diff = hit - need
    gap, lo, hi = S.clustered_bootstrap(lambda i: float(np.mean(diff[i])), weeks, n_boot=2000)
    print(f"    right {hit.mean():.1%}, needed {need.mean():.1%}: {gap:+.1%} "
          f"[{lo:+.1%}, {hi:+.1%}] with weeks kept whole")
    half = n // 2
    print(f"    first half {hit[:half].mean():.1%} on {half}, second half "
          f"{hit[half:].mean():.1%} on {n - half}")
    print("    Not measured: the closing line. Prices are read when a pick is posted "
          "and not again at kickoff.")


if __name__ == "__main__":
    main()
