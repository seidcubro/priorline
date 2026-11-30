"""Which board does the record grade: the last one before kickoff, or the best one of the week?

The board is rebuilt many times before a game, and every build is kept in
prop_edges_history. When the game is graded, grade_edges.py takes ONE row per
player, game and market out of all of those builds, ordered by best_bet, then
expected value, then id. Nothing in that order is time. So what goes in the
record is the build where the pick looked best at any point in the week: the
best price it was ever shown at, and whichever side and tier it had then.

That may be what I want and it may not. What somebody saw on Sunday morning
is the last build before kickoff. If the line moved against a pick on
Saturday, the record still carries Tuesday's price. If a pick was elite on
Wednesday and strong by Sunday, the record may say elite.

This measures how far apart the two are on every graded live pick this
season. It reads and prints. There is no INSERT, UPDATE or DELETE in it.

    sh lab/run.sh research_record_snapshot.py

How to read it. If the two agree on nearly every pick, there is nothing to
fix. If they differ, the lines that matter are the last ones: the record's
rate and needed rate beside what the same picks would show graded at the last
board. A record that needs less than the last board did is quoting prices
nobody could still get by game day.
"""

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

import build_prop_edges as bp

SQL = """
WITH graded AS (
    SELECT r.edge_id, r.player_id, r.game_date, r.market_code, r.actual, r.hit,
           r.line, r.recommended_side AS side, r.edge_tier AS tier, r.price_american AS price,
           h.event_id, h.player_name, h.created_at AS seen_at, h.commence_time
    FROM prop_edge_results r
    JOIN prop_edges_history h ON h.id = r.edge_id
    WHERE r.source = 'live' AND r.actual IS NOT NULL AND r.season = :season
),
last_build AS (
    SELECT g.edge_id, MAX(h.created_at) AS at
    FROM graded g
    JOIN prop_edges_history h
      ON h.event_id = g.event_id AND h.player_name = g.player_name
     AND h.market_code = g.market_code AND h.created_at < g.commence_time
    GROUP BY g.edge_id
)
SELECT DISTINCT ON (g.edge_id)
       g.*, lb.at AS last_at,
       h.id AS last_id, h.line AS last_line, h.recommended_side AS last_side,
       h.edge_tier AS last_tier, h.price_american AS last_price,
       (SELECT COUNT(DISTINCT h2.created_at) FROM prop_edges_history h2
         WHERE h2.event_id = g.event_id AND h2.player_name = g.player_name
           AND h2.market_code = g.market_code) AS builds
FROM graded g
JOIN last_build lb ON lb.edge_id = g.edge_id
JOIN prop_edges_history h
  ON h.event_id = g.event_id AND h.player_name = g.player_name
 AND h.market_code = g.market_code AND h.created_at = lb.at
ORDER BY g.edge_id, h.best_bet DESC, h.expected_value DESC NULLS LAST, h.id
"""


def needed(price):
    price = pd.to_numeric(price, errors="coerce")
    return np.where(price > 0, 100.0 / (price + 100.0), -price / (-price + 100.0))


def won(actual, line, side):
    """True, False, or None for a push or a side that is not a bet."""
    if pd.isna(actual) or pd.isna(line) or actual == line or side not in ("over", "under"):
        return None
    return bool(actual > line) if side == "over" else bool(actual < line)


def line(label, hit, need):
    ok = hit.notna() & pd.notna(need)
    if ok.sum() < 30:
        return f"  {label:<44}{int(ok.sum()):>6}   too few to read"
    h, n = hit[ok].astype(float).mean(), float(np.mean(need[ok]))
    return f"  {label:<44}{int(ok.sum()):>6}{h:>8.1%}{n:>9.1%}   {h - n:+.1%}"


def main():
    eng = create_engine(bp.DATABASE_URL, future=True)
    season = pd.read_sql(text("SELECT MAX(season) s FROM prop_edge_results WHERE source = 'live'"),
                         eng)["s"].iloc[0]
    try:
        d = pd.read_sql(text(SQL), eng, params={"season": int(season)})
    except Exception as err:   # noqa: BLE001
        print(f"NOT MEASURED: the query did not run: {type(err).__name__}: {str(err)[:300]}")
        return
    if d.empty:
        print("NOT MEASURED: no graded live pick could be tied to a board built before its kickoff.")
        return
    d["rec_need"], d["last_need"] = needed(d["price"]), needed(d["last_price"])
    d["rec_hit"] = [won(a, l, s) for a, l, s in zip(d["actual"], d["line"], d["side"])]
    d["last_hit"] = [won(a, l, s) for a, l, s in zip(d["actual"], d["last_line"], d["last_side"])]
    d["rec_hit"], d["last_hit"] = d["rec_hit"].astype("object"), d["last_hit"].astype("object")
    n = len(d)
    late = d["seen_at"] >= d["commence_time"]
    print(f"{n:,} graded live picks in {int(season)}, each tied to the last board built before "
          f"its kickoff")
    print(f"  boards built per pick: median {d['builds'].median():.0f}, most {d['builds'].max():.0f}")
    print()
    print("  how often the record's row is not the last board's row:")
    for label, mask in (
            ("a different build", d["seen_at"] != d["last_at"]),
            ("a different line", d["line"] != d["last_line"]),
            ("a different price", d["price"] != d["last_price"]),
            ("a different tier", d["tier"] != d["last_tier"]),
            ("the other side", d["side"] != d["last_side"]),
            ("recorded from a build AFTER kickoff", late)):
        print(f"    {label:<40}{int(mask.sum()):>6}  {mask.mean():>6.1%}")
    cheaper = d["rec_need"] < d["last_need"] - 1e-9
    print(f"    the record's price needs less than the last board's{'':<5}{int(cheaper.sum()):>6}"
          f"  {cheaper.mean():>6.1%}")
    print()
    print(f"  {'':<44}{'picks':>6}{'hit':>8}{'needed':>9}   hit - needed")
    for tier in ("elite", "strong", None):
        name = tier or "every tier"
        rec = d if tier is None else d[d["tier"] == tier]
        last = d if tier is None else d[d["last_tier"] == tier]
        print(line(f"{name}, as the record has it", rec["rec_hit"], rec["rec_need"]))
        print(line(f"{name}, graded at the last board", last["last_hit"], last["last_need"]))
    moved = d[(d["tier"] == "elite") != (d["last_tier"] == "elite")]
    print()
    print(f"  {len(moved)} picks are elite in one and not the other:")
    print(f"    elite in the record only: {int((moved['tier'] == 'elite').sum())}, "
          f"elite at the last board only: {int((moved['last_tier'] == 'elite').sum())}")
    print()
    print("  Nothing was written.")


if __name__ == "__main__":
    main()
