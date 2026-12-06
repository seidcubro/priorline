"""Grade historical prop edges against what actually happened.

Every edge carries a predicted win probability. Grading is what makes that
number accountable: match each past edge to the player's real stat line for
that game, decide whether the recommended side won, and store it. That gives
both a per-player track record for the profile page and the aggregate
calibration check -- do picks quoted at 80% actually win 80% of the time?

Name matching is the fiddly part: sportsbook feeds spell the same player
several ways ("TJ Hockenson" vs "T.J. Hockenson"), so names are normalised the
same way `build_prop_edges.py` does before joining.

Kickoff times are UTC, so a Sunday-night game lands on the following calendar
day. Matching therefore allows a +/- 1 day window and prefers the closest game.
"""

import os
import sys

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


def norm_name(name: str) -> str:
    """Match `build_prop_edges.py`'s normalisation exactly."""
    return " ".join((name or "").lower().replace(".", "").replace("-", " ").split())


# Which board a pick is graded from.
#
# History keeps one row per prop per book, refreshed on every build while the
# book still posts the prop and frozen when it stops. Until 6 December 2026
# the record took the best row among ALL of them. A book that pulled a prop on
# Wednesday left Wednesday's price behind, and if that price was the best one
# the record carried it, though nobody could get it by game day. Measured on
# 4,517 graded picks that flattered the record by about half a point.
#
# last_board: only the rows that were on the last board the prop appeared on
# before kickoff, and the best of those, in the order the site shows them.
# best_of_week: the old rule, kept so the change can be undone by running
# once with GRADE_POLICY=best_of_week. History is never written to here, so
# either record can always be rebuilt from it.
POLICY = os.getenv("GRADE_POLICY", "last_board")
POOLS = {
    "best_of_week": "prop_edges_history",
    "last_board": """(
    SELECT * FROM (
        SELECT h.*, MAX(h.archived_at) OVER (
                   PARTITION BY h.player_name, h.market_code, h.commence_time) AS last_seen
        FROM prop_edges_history h) x
    WHERE x.archived_at = x.last_seen)""",
}

GRADE_SQL = """
INSERT INTO prop_edge_results (
    edge_id, player_id, player_name, game_date, market_code, line, projection,
    projection_median,
    recommended_side, win_prob, win_prob_raw, win_prob_model, edge_tier, actual, hit,
    home_team, away_team, bookmaker_title, price_american,
    -- Carried through from the board, not left for the backfill to supply.
    --
    -- expected_value was NULL on every live-graded row while all 5,476
    -- reconstructed rows had it, so the track record's average EV for the
    -- current season averaged a column of nulls and showed nothing. best_bet
    -- was worse: NULL on all 5,517 rows, both sources, so the flag for the one
    -- selection on this board with a verified out-of-sample edge could not be
    -- scored against results at all.
    expected_value, ev_per_unit, best_bet, grading_policy,
    -- Stamp the season, the way the backfill does.
    --
    -- This column was left NULL on live grades, so the first real picks of 2026
    -- landed in the table and then failed every season filter on the track
    -- record page. The reconstructed rows all carry one, so the live ones
    -- looked like they had simply not been graded.
    --
    -- A season runs into January, so anything before March belongs to the
    -- previous year.
    season
)
-- One row per player/game/market. Every sportsbook prices the same prop, so an
-- ungraded join records the identical pick three times and inflates the sample.
-- Keep the strongest edge, which is the one the site actually surfaces.
SELECT DISTINCT ON (g.player_id, g.game_date, e.market_code)
    e.id,
    g.player_id,
    e.player_name,
    g.game_date,
    e.market_code,
    e.line,
    e.projection,
    e.projection_median,
    e.recommended_side,
    e.win_prob,
    e.win_prob_raw,
    e.win_prob_model,
    e.edge_tier,
    g.actual,
    CASE
        WHEN g.actual = e.line THEN NULL                       -- push
        WHEN e.recommended_side = 'over'  THEN g.actual > e.line
        WHEN e.recommended_side = 'under' THEN g.actual < e.line
        ELSE NULL
    END AS hit,
    e.home_team,
    e.away_team,
    e.bookmaker_title,
    e.price_american,
    e.expected_value,
    e.ev_per_unit,
    e.best_bet,
    CAST(:policy AS text),
    EXTRACT(YEAR FROM g.game_date)::int
        - CASE WHEN EXTRACT(MONTH FROM g.game_date) < 3 THEN 1 ELSE 0 END
-- History, not the live table.
--
-- prop_edges is truncated on every build, and a stat line arrives a day after
-- kickoff, so grading the live table can only ever catch a game whose results
-- happened to land before the next rebuild. Monday night 2026-09-14 did not:
-- 24 published picks were wiped before their own box scores were ingested.
-- prop_edges_history keeps every board, so a pick stays gradeable for as long
-- as it takes the data to show up.
FROM __POOL__ e
JOIN LATERAL (
    SELECT
        pgs.player_id,
        pgs.game_date,
        CASE m.stat_field
            WHEN 'receiving_yards' THEN pgs.receiving_yards
            WHEN 'receptions'      THEN pgs.receptions
            WHEN 'receiving_tds'   THEN pgs.receiving_tds
            WHEN 'rushing_yards'   THEN pgs.rushing_yards
            WHEN 'carries'         THEN pgs.carries
            WHEN 'rushing_tds'     THEN pgs.rushing_tds
            WHEN 'passing_yards'   THEN pgs.passing_yards
            WHEN 'attempts'        THEN pgs.attempts
            WHEN 'completions'     THEN pgs.completions
            WHEN 'passing_tds'     THEN pgs.passing_tds
        END::float8 AS actual
    FROM player_game_stats_app pgs
    JOIN players p ON p.external_id = pgs.player_id
    JOIN prop_markets m ON m.code = e.market_code
    WHERE lower(replace(replace(p.name, '.', ''), '-', ' ')) =
          lower(replace(replace(e.player_name, '.', ''), '-', ' '))
      AND pgs.game_date BETWEEN (e.commence_time AT TIME ZONE 'America/New_York')::date - 1
                            AND (e.commence_time AT TIME ZONE 'America/New_York')::date + 1
      -- Inside the LATERAL, not outside it.
      --
      -- The outer query filters g.actual IS NOT NULL, which runs after this
      -- LIMIT 1 has already chosen a row. Two players normalise to the same
      -- name in 34 cases (Aaron Brewer, A.J. Green, Connor McGovern and so on),
      -- and if the wrong one sorts first the pick is dropped entirely rather
      -- than graded against the right player. No priced player currently has an
      -- ambiguous name, so this has never fired, but the cost of it firing is a
      -- silently ungraded pick and the cost of preventing it is one line.
      AND CASE m.stat_field
            WHEN 'receiving_yards' THEN pgs.receiving_yards
            WHEN 'receptions'      THEN pgs.receptions
            WHEN 'receiving_tds'   THEN pgs.receiving_tds
            WHEN 'rushing_yards'   THEN pgs.rushing_yards
            WHEN 'carries'         THEN pgs.carries
            WHEN 'rushing_tds'     THEN pgs.rushing_tds
            WHEN 'passing_yards'   THEN pgs.passing_yards
            WHEN 'attempts'        THEN pgs.attempts
            WHEN 'completions'     THEN pgs.completions
            WHEN 'passing_tds'     THEN pgs.passing_tds
          END IS NOT NULL
    ORDER BY abs(pgs.game_date - (e.commence_time AT TIME ZONE 'America/New_York')::date)
    LIMIT 1
) g ON TRUE
WHERE e.commence_time IS NOT NULL
  AND g.actual IS NOT NULL
-- Keep the row the site actually shows.
--
-- This kept whichever book gave the biggest raw edge, while the board and the
-- API surface the best expected value, which is a different row whenever the
-- books disagree on price. So the record was grading a pick nobody was shown:
-- on 300 graded live picks the stored price was the best available only 74% of
-- the time, leaving 4.6 cents on average against a board that had already found
-- the better number. The record has to describe the product.
--
-- Same ordering as routes/edges.py, including best_bet first, so a tie between
-- two books breaks the same way in both places.
ORDER BY g.player_id, g.game_date, e.market_code,
         e.best_bet DESC, e.expected_value DESC NULLS LAST, e.id
ON CONFLICT (player_id, game_date, market_code) DO UPDATE SET
    edge_id   = EXCLUDED.edge_id,
    line      = EXCLUDED.line,
    projection = EXCLUDED.projection,
    projection_median = EXCLUDED.projection_median,
    recommended_side = EXCLUDED.recommended_side,
    win_prob  = EXCLUDED.win_prob,
    win_prob_raw = EXCLUDED.win_prob_raw,
    win_prob_model = EXCLUDED.win_prob_model,
    edge_tier = EXCLUDED.edge_tier,
    actual    = EXCLUDED.actual,
    hit       = EXCLUDED.hit,
    home_team = EXCLUDED.home_team,
    away_team = EXCLUDED.away_team,
    bookmaker_title = EXCLUDED.bookmaker_title,
    price_american  = EXCLUDED.price_american,
    -- Updated too, so rows graded before these were carried get filled in on
    -- the next run rather than staying null forever.
    expected_value  = EXCLUDED.expected_value,
    ev_per_unit     = EXCLUDED.ev_per_unit,
    best_bet        = EXCLUDED.best_bet,
    grading_policy  = EXCLUDED.grading_policy,
    graded_at = NOW();
"""


# Fill in results for rows that are already in the record but ungraded.
#
# The main statement grades by joining the board. That cannot reach a row which
# has no board behind it any more: a pick recovered by recover_live_picks.py,
# or one whose game was rebuilt away before prop_edges_history existed. Those
# sit in the record with a NULL actual and would stay there forever.
#
# Same matching rule as the main statement, including the plus or minus one day
# window, because a Sunday night kickoff lands on the Monday in UTC.
PENDING_SQL = """
UPDATE prop_edge_results r
SET actual = g.actual,
    hit = CASE
            WHEN g.actual = r.line THEN NULL
            WHEN r.recommended_side = 'over'  THEN g.actual > r.line
            WHEN r.recommended_side = 'under' THEN g.actual < r.line
          END,
    graded_at = NOW()
FROM (
    SELECT pgs.player_id, pgs.game_date, m.code AS market_code,
           CASE m.stat_field
             WHEN 'receiving_yards' THEN pgs.receiving_yards
             WHEN 'receptions'      THEN pgs.receptions
             WHEN 'receiving_tds'   THEN pgs.receiving_tds
             WHEN 'rushing_yards'   THEN pgs.rushing_yards
             WHEN 'carries'         THEN pgs.carries
             WHEN 'rushing_tds'     THEN pgs.rushing_tds
             WHEN 'passing_yards'   THEN pgs.passing_yards
             WHEN 'attempts'        THEN pgs.attempts
             WHEN 'completions'     THEN pgs.completions
             WHEN 'passing_tds'     THEN pgs.passing_tds
           END::float8 AS actual
    FROM player_game_stats_app pgs
    CROSS JOIN prop_markets m
) g
WHERE r.actual IS NULL
  AND g.actual IS NOT NULL
  AND g.player_id = r.player_id
  AND g.market_code = r.market_code
  AND g.game_date BETWEEN r.game_date - 1 AND r.game_date + 1;
"""


# Grade a player who took the field and recorded nothing.
#
# The main statement needs a stat line, and a receiver who plays 38 snaps and
# is never thrown to does not have one. Every book settles that prop: the over
# lost and the under won. The record was leaving it out. Through week 9 of 2026
# that was 55 posted props, 46 of them overs (research_thin_role.py), so the
# hole sat almost entirely on one side and flattered it. Seven were elite picks
# and six of those were losses. Van Jefferson over 1.5 catches on 12 November,
# posted as an elite pick and caught none, is the one that showed it.
#
# A snap on offense is the test. No snap row means he did not play, the bet was
# void, and leaving it ungraded is right. The week is pinned by the kickoff
# date, because the snap counts carry a week and no date.
#
# It only adds rows. A real stat line that turns up later replaces the zero,
# because the main statement updates on conflict and this one does nothing.
ZERO_SQL = """
INSERT INTO prop_edge_results (
    edge_id, player_id, player_name, game_date, market_code, line, projection,
    projection_median,
    recommended_side, win_prob, win_prob_raw, win_prob_model, edge_tier, actual, hit,
    home_team, away_team, bookmaker_title, price_american,
    expected_value, ev_per_unit, best_bet, grading_policy,
    season
)
SELECT DISTINCT ON (g.player_id, g.game_date, e.market_code)
    e.id,
    g.player_id,
    e.player_name,
    g.game_date,
    e.market_code,
    e.line,
    e.projection,
    e.projection_median,
    e.recommended_side,
    e.win_prob,
    e.win_prob_raw,
    e.win_prob_model,
    e.edge_tier,
    0::float8,
    CASE
        WHEN e.line = 0 THEN NULL
        WHEN e.recommended_side = 'over'  THEN FALSE
        WHEN e.recommended_side = 'under' THEN TRUE
        ELSE NULL
    END,
    e.home_team,
    e.away_team,
    e.bookmaker_title,
    e.price_american,
    e.expected_value,
    e.ev_per_unit,
    e.best_bet,
    CAST(:policy AS text),
    EXTRACT(YEAR FROM g.game_date)::int
        - CASE WHEN EXTRACT(MONTH FROM g.game_date) < 3 THEN 1 ELSE 0 END
FROM __POOL__ e
JOIN LATERAL (
    SELECT sc.player_id, cal.game_date
    FROM players p
    JOIN snap_counts sc ON sc.player_id = p.external_id
                       AND sc.offense_snaps > 0
    JOIN (
        SELECT DISTINCT season, week, game_date FROM player_game_stats_app
    ) cal ON cal.season = sc.season AND cal.week = sc.week
    WHERE lower(replace(replace(p.name, '.', ''), '-', ' ')) =
          lower(replace(replace(e.player_name, '.', ''), '-', ' '))
      AND cal.game_date BETWEEN (e.commence_time AT TIME ZONE 'America/New_York')::date - 1
                            AND (e.commence_time AT TIME ZONE 'America/New_York')::date + 1
    ORDER BY abs(cal.game_date - (e.commence_time AT TIME ZONE 'America/New_York')::date)
    LIMIT 1
) g ON TRUE
WHERE e.commence_time IS NOT NULL
  AND NOT EXISTS (
        SELECT 1 FROM prop_edge_results r
        WHERE r.player_id = g.player_id
          AND r.market_code = e.market_code
          AND r.game_date BETWEEN g.game_date - 1 AND g.game_date + 1)
ORDER BY g.player_id, g.game_date, e.market_code,
         e.best_bet DESC, e.expected_value DESC NULLS LAST, e.id
ON CONFLICT (player_id, game_date, market_code) DO NOTHING
RETURNING player_name, game_date, market_code, recommended_side, line,
          edge_tier, hit;
"""


def sql(statement):
    return text(statement.replace("__POOL__", POOLS[POLICY]))


def prepare(conn):
    """The column the policy is stamped in, and one copy of the record as it
    stood before the policy changed. Both are made once and left alone after."""
    conn.execute(text("ALTER TABLE prop_edge_results ADD COLUMN IF NOT EXISTS grading_policy TEXT"))
    conn.execute(text("CREATE TABLE IF NOT EXISTS prop_edge_results_before_last_board AS "
                      "SELECT * FROM prop_edge_results"))


NEED = ("CASE WHEN price_american > 0 THEN 100.0 / (price_american + 100) "
        "ELSE -price_american / (-price_american + 100.0) END")
TIERS_SQL = f"""
SELECT COALESCE(edge_tier, '-') AS tier, COUNT(*) AS n,
       AVG(CASE WHEN hit THEN 1.0 ELSE 0.0 END) AS hit, AVG({NEED}) AS need
FROM {{table}}
WHERE source = 'live' AND hit IS NOT NULL AND price_american IS NOT NULL
  AND season = (SELECT MAX(season) FROM prop_edge_results WHERE source = 'live')
GROUP BY ROLLUP (edge_tier) ORDER BY GROUPING(edge_tier) DESC, n DESC
"""
CHANGED_SQL = """
SELECT n.player_name, n.game_date, n.market_code,
       o.recommended_side AS was_side, o.line AS was_line, o.price_american AS was_price,
       o.edge_tier AS was_tier, o.hit AS was_hit,
       n.recommended_side AS side, n.line, n.price_american AS price,
       n.edge_tier AS tier, n.hit
FROM prop_edge_results n
JOIN record_before o USING (player_id, game_date, market_code)
WHERE (o.recommended_side, o.line, o.price_american, o.edge_tier, o.hit)
      IS DISTINCT FROM (n.recommended_side, n.line, n.price_american, n.edge_tier, n.hit)
ORDER BY n.game_date, n.player_name, n.market_code
"""


def preview_policy(engine, every):
    """What grading under POLICY would change, pick by pick, and what the
    record would then read. Everything is rolled back."""
    conn = engine.connect()
    tx = conn.begin()
    try:
        prepare(conn)
        conn.execute(text("CREATE TEMP TABLE record_before AS SELECT * FROM prop_edge_results"))
        conn.execute(sql(GRADE_SQL), {"policy": POLICY})
        was = conn.execute(text(TIERS_SQL.format(table="record_before"))).mappings().all()
        now = {r["tier"] if r["tier"] != "-" or i else "every tier": r for i, r in enumerate(
            conn.execute(text(TIERS_SQL.format(table="prop_edge_results"))).mappings().all())}
        changed = conn.execute(text(CHANGED_SQL)).mappings().all()
        added = conn.execute(text(
            "SELECT COUNT(*) FROM prop_edge_results n WHERE NOT EXISTS (SELECT 1 FROM record_before o "
            "WHERE (o.player_id, o.game_date, o.market_code) = "
            "(n.player_id, n.game_date, n.market_code))")).scalar()
    finally:
        tx.rollback()
        conn.close()
    print(f"DRY RUN under {POLICY}. Nothing was written.")
    print(f"{len(changed)} recorded pick(s) would change, {added} would be graded for the first time")
    print(f"\n  {'this season, live':<22}{'picks':>7}{'hit':>8}{'needed':>9}{'':>4}"
          f"{'picks':>7}{'hit':>8}{'needed':>9}")
    print(f"  {'':<22}{'as it stands':>24}{'':>4}{'under ' + POLICY:>24}")
    for i, r in enumerate(was):
        name = r["tier"] if r["tier"] != "-" or i else "every tier"
        a = now.get(name)
        after = f"{a['n']:>7}{float(a['hit']):>8.1%}{float(a['need']):>9.1%}" if a else f"{'none':>24}"
        print(f"  {name:<22}{r['n']:>7}{float(r['hit']):>8.1%}{float(r['need']):>9.1%}{'':>4}{after}")
    flips = sum(1 for r in changed if r["was_hit"] is not None and r["hit"] is not None
                and r["was_hit"] != r["hit"])
    print(f"\n  of the changed picks: {sum(1 for r in changed if r['was_price'] != r['price'])} "
          f"another price, {sum(1 for r in changed if r['was_line'] != r['line'])} another line, "
          f"{sum(1 for r in changed if r['was_tier'] != r['tier'])} another tier, "
          f"{sum(1 for r in changed if r['was_side'] != r['side'])} the other side, "
          f"{flips} a win that becomes a loss or a loss a win")
    shown = changed if every else changed[:25]
    for r in shown:
        print(f"  {r['game_date']}  {(r['player_name'] or '')[:22]:<23}{r['market_code']:<17}"
              f"{r['was_side'] or '-':<6}{r['was_line']!s:>6}{r['was_price']!s:>6} {r['was_tier'] or '-':<7}"
              f"-> {r['side'] or '-':<6}{r['line']!s:>6}{r['price']!s:>6} {r['tier'] or '-':<7}")
    if len(changed) > len(shown):
        print(f"  ... and {len(changed) - len(shown)} more: add --all to list every one")


def grade_zeros(engine, keep):
    """Add the played-and-recorded-nothing picks. With keep False it shows
    what it would add and rolls back."""
    conn = engine.connect()
    tx = conn.begin()
    try:
        rows = conn.execute(sql(ZERO_SQL), {"policy": POLICY}).mappings().all()
        if keep:
            tx.commit()
        else:
            tx.rollback()
    except Exception as exc:
        tx.rollback()
        print(f"grading at zero failed and was skipped: {exc}")
        return
    finally:
        conn.close()
    if not rows:
        print("no one played without a stat line")
        return
    lost = sum(1 for r in rows if r["hit"] is False)
    won = sum(1 for r in rows if r["hit"] is True)
    verb = "graded" if keep else "would grade"
    print(f"{verb} {len(rows)} prop(s) at zero for players who took a snap and "
          f"recorded nothing: {lost} lost, {won} won")
    if not keep:
        for r in sorted(rows, key=lambda r: (str(r["game_date"]), r["player_name"])):
            print(f"  {r['game_date']}  {r['player_name']:<24}{r['market_code']:<18}"
                  f"{r['recommended_side']:<6}{float(r['line']):>6}  {r['edge_tier']}")


def main():
    engine = create_engine(DATABASE_URL, future=True)
    if POLICY not in POOLS:
        sys.exit(f"GRADE_POLICY must be one of {', '.join(POOLS)}")
    if "--preview-policy" in sys.argv:
        preview_policy(engine, every="--all" in sys.argv)
        return
    if "--preview-zero" in sys.argv:
        grade_zeros(engine, keep=False)
        return
    with engine.begin() as conn:
        n_edges = conn.execute(text("SELECT count(*) FROM prop_edges")).scalar()
        before = conn.execute(text(
            "SELECT count(*) FROM prop_edge_results WHERE source = 'live'")).scalar()
        prepare(conn)
        conn.execute(sql(GRADE_SQL), {"policy": POLICY})
        pending = conn.execute(text(PENDING_SQL)).rowcount
        if pending:
            print(f"filled in {pending} previously ungraded row(s)")
    # Its own transaction, so a fault here cannot undo the grades above.
    grade_zeros(engine, keep=True)
    with engine.begin() as conn:
        live = conn.execute(text(
            "SELECT count(*) FROM prop_edge_results WHERE source = 'live'")).scalar()
        total = conn.execute(text("SELECT count(*) FROM prop_edge_results")).scalar()

        # Count what this run did, not the size of the whole table.
        #
        # This printed the full row count against the size of the current board,
        # so a routine grade of a 46 row board reported "graded 7125/46 edges",
        # which is not a ratio of anything. Most of those rows are the
        # reconstructed backtest and were not graded by this run at all.
        print(f"graded under {POLICY}")
        print(f"{live - before} newly graded, {live} live rows from a board of "
              f"{n_edges}, {total} in the record including the backtest")

        print("\n-- calibration: does a quoted win probability hold up? --")
        rows = conn.execute(text("""
            SELECT
              width_bucket(win_prob, 0.5, 1.0, 5) AS b,
              round(min(win_prob)::numeric, 2) AS lo,
              round(max(win_prob)::numeric, 2) AS hi,
              count(*) AS n,
              round(avg(win_prob)::numeric, 3) AS predicted,
              round(avg(CASE WHEN hit THEN 1.0 ELSE 0.0 END)::numeric, 3) AS actual_hit_rate
            FROM prop_edge_results
            WHERE hit IS NOT NULL
            GROUP BY b ORDER BY b
        """)).mappings().all()
        print(f"{'range':<16}{'n':>6}{'predicted':>12}{'actual':>10}")
        for r in rows:
            print(f"{str(r['lo']) + '-' + str(r['hi']):<16}{r['n']:>6}"
                  f"{float(r['predicted']):>12.3f}{float(r['actual_hit_rate']):>10.3f}")

        print("\n-- hit rate by tier --")
        rows = conn.execute(text("""
            SELECT edge_tier, count(*) n,
                   round(avg(CASE WHEN hit THEN 1.0 ELSE 0.0 END)::numeric, 3) hit_rate,
                   round(avg(win_prob)::numeric, 3) avg_predicted
            FROM prop_edge_results WHERE hit IS NOT NULL
            GROUP BY edge_tier ORDER BY avg_predicted DESC
        """)).mappings().all()
        for r in rows:
            print(f"  {r['edge_tier']:<8} n={r['n']:<5} hit={float(r['hit_rate']):.3f} "
                  f"predicted={float(r['avg_predicted']):.3f}")

        print("\n-- hit rate by market --")
        rows = conn.execute(text("""
            SELECT market_code, count(*) n,
                   round(avg(CASE WHEN hit THEN 1.0 ELSE 0.0 END)::numeric, 3) hit_rate
            FROM prop_edge_results WHERE hit IS NOT NULL
            GROUP BY market_code ORDER BY n DESC
        """)).mappings().all()
        for r in rows:
            print(f"  {r['market_code']:<18} n={r['n']:<5} hit={float(r['hit_rate']):.3f}")


if __name__ == "__main__":
    main()
