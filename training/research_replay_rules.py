"""What the season replay would say with the three lift rules applied back.

The replay the site quotes sorts this season's picks into tiers by the ranking
rule alone. Three rules added since then lift picks to a tier after the
ranking, and the replay does not know about any of them:

    1. A quarterback's rushing under on a high line is elite.
    2. A passing touchdowns pick given a 60% chance or better is elite.
    3. A running back's carries under is at least strong, and his over small,
       when his team is missing a usual starting lineman.

This asks what the elite tier's record would be with the first two applied to
every week, and says plainly why the third cannot be.

It reads and prints. It does not write to any table: there is no INSERT,
UPDATE or DELETE in this file, and it never calls the replay's own save().

    sh lab/run.sh research_replay_rules.py

How far to trust each line it prints:

The base line must match what /record/replay serves. If it does not, stop
there: this file has drifted from replay_current_rules.py and nothing under it
means anything.

Rule 1 uses only the position, the side and the line, all of which were the
same on the day. That replay is sound.

Rule 2 uses the chance that was PUBLISHED with each pick. The way that chance
is calculated was changed during the season, so a pick from September carries
a chance from a calculation the board no longer uses. That line is what the
rule would have done with the numbers of the day, not with today's.

Rule 3 needs to know which linemen were out before each game. That was not
stored for earlier weeks. It is graded forward in shadow (line_out_v1 in
shadow_numbers) and is left out here.
"""

import numpy as np
import pandas as pd
import stats_ci as S
from sqlalchemy import create_engine, text

import build_prop_edges as bp
import gap_tier
import replay_current_rules as R

KEYS = ["game_date", "player_name", "market_code", "line"]


def extra(eng):
    """Side, published chance and position for each graded pick.

    Returns the rows and whether the position could be read. The graded
    record keeps the player by his league id, which the players table holds
    as external_id. If that join fails the caller is told, and says so in
    place of a number: a query that did not run is not the same as a rule
    that found nothing."""
    base = """
        SELECT r.game_date, r.player_name, r.market_code, r.line,
               r.recommended_side AS side, r.win_prob AS chance{pos}
        FROM prop_edge_results r{join}
        WHERE r.hit IS NOT NULL AND r.line IS NOT NULL
        ORDER BY r.game_date, r.player_name, r.market_code, r.line, r.edge_id
    """
    try:
        x = pd.read_sql(text(base.format(
            pos=", p.position",
            join=" LEFT JOIN players p ON p.external_id = r.player_id")), eng)
        known = bool(x["position"].notna().any())
    except Exception as err:   # noqa: BLE001
        print(f"  position not readable: {type(err).__name__}: {str(err)[:200]}")
        x = pd.read_sql(text(base.format(pos="", join="")), eng)
        x["position"], known = None, False
    return x.drop_duplicates(subset=KEYS), known


def line(label, s):
    if len(s) < 30:
        return f"  {label:<46}{len(s):>6}   too few to read"
    diff = (s["hit"] - s["needed"]).to_numpy(dtype=float)
    r, lo, hi = S.clustered_bootstrap(lambda i: float(np.mean(diff[i])),
                                      s["cluster"].to_numpy(), n_boot=2000)
    return (f"  {label:<46}{len(s):>6}{s['hit'].mean():>8.1%}{s['needed'].mean():>9.1%}"
            f"   {r:+.1%} [{lo:+.1%}, {hi:+.1%}]")


def main():
    eng = create_engine(bp.DATABASE_URL, future=True)
    d = R.load(eng)
    more, positions = extra(eng)
    d = d.merge(more, on=KEYS, how="left")
    live = d[(d["source"] == "live") & (d["week"] > 0)].copy()
    back = d[d["source"] == "backtest"]
    weeks = sorted(live["week"].unique())
    print(f"{len(live):,} live graded props, weeks {weeks[0]} to {weeks[-1]}")

    # The replay's own walk forward, line for line, so the base matches it.
    live["tier"] = ""
    for w in weeks:
        cfg = R.decide(live[live["week"] < w], back)
        idx = live.index[live["week"] == w]
        labels = R.tier_week(live.loc[idx], cfg).tolist()
        if gap_tier.PRICE_TIERS:
            implied = [None if pd.isna(v) else float(v) for v in live.loc[idx, "needed"]]
            labels = gap_tier.recut_by_price(labels, implied, [True] * len(idx))
        live.loc[idx, "tier"] = labels
    live = live[live["needed"].notna()]

    qb = bp.QB_RUSH_ELITE or {}
    rule1 = ((live["position"] == "QB") & (live["side"] == "under")
             & live.apply(lambda r: r["market_code"] in qb
                          and float(r["line"]) > qb[r["market_code"]], axis=1))
    rule2 = ((live["market_code"] == "pass_td")
             & (pd.to_numeric(live["chance"], errors="coerce") >= bp.PASS_TD_ELITE))
    base = live["tier"] == "elite"

    print()
    print(f"  {'elite tier':<46}{'picks':>6}{'hit':>8}{'needed':>9}   hit - needed")
    not_run = f"  {'':<46}   NOT MEASURED: positions could not be read"
    print(line("as the replay has it (must match the site)", live[base]))
    print(line("  + quarterback rushing unders", live[base | rule1]) if positions
          else not_run.replace(" " * 46, f"{'  + quarterback rushing unders':<46}", 1))
    print(line("  + passing touchdowns at 60% or better", live[base | rule2]))
    print(line("  + both", live[base | rule1 | rule2]) if positions
          else not_run.replace(" " * 46, f"{'  + both':<46}", 1))
    print()
    print("  the picks each rule would add, on their own:")
    print(line("quarterback rushing unders, not already elite", live[rule1 & ~base])
          if positions else "  quarterback rushing unders: NOT MEASURED")
    print(line("passing touchdowns at 60%+, not already elite", live[rule2 & ~base]))
    print()
    rules = [("passing touchdowns at 60%+", rule2 & ~base)]
    if positions:
        rules.insert(0, ("quarterback rushing unders", rule1 & ~base))
    for name, mask in rules:
        by = live[mask].groupby("week")["hit"].agg(["count", "mean"])
        print(f"  {name} by week: " + (", ".join(
            f"wk{int(w)} {int(r['count'])} at {r['mean']:.0%}" for w, r in by.iterrows())
            or "none"))
    print()
    print("  Not applied: carries with a usual starting lineman out. Which linemen were")
    print("  out before each game was not stored for earlier weeks. It is graded forward")
    print("  as line_out_v1 in shadow_numbers.")
    print()
    print("  Nothing was written. The site's figure is unchanged.")


if __name__ == "__main__":
    main()
