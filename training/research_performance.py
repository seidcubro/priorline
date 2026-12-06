"""How good are the picks, on the live season only, measured every way that matters.

Reads marketing/.cache/record.pkl (python lab/training/pull_record.py first),
which is the public record: one row a graded pick, at the price recorded.
Only the current season is live. Earlier seasons in that file were rebuilt
after the fact and are left out of every table here.

    python lab/training/research_performance.py

For each market and each tier: picks, hit rate, the rate the prices needed,
units won at one unit a pick at the recorded price, and an interval on hit
less needed from resampling whole weeks (picks in one week share games, so
they are not independent). Then whether the chance we quoted was any better
than the chance the price itself implied (Brier score and log loss, lower is
better), and whether a quoted chance comes true as often as it says.

What it cannot say: anything by hours before kickoff or by model version.
The record keeps one row a pick and neither of those is in it.
It reads and prints. Nothing is written.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "training"))
import stats_ci as S  # noqa: E402

MIN = 100       # under this many picks a row says so and gives no interval


def interval(d):
    if len(d) < MIN or d["week"].nunique() < 4:
        return "too few for an interval"
    rng = np.random.default_rng(0)
    weeks = d["week"].unique()
    by = {w: g for w, g in d.groupby("week")}
    got = []
    for _ in range(2000):
        s = pd.concat([by[w] for w in rng.choice(weeks, len(weeks))])
        got.append(s["hit"].mean() - s["need"].mean())
    lo, hi = np.percentile(got, [2.5, 97.5])
    return f"[{lo:+.1%}, {hi:+.1%}]"


def row(label, d):
    if d.empty:
        return f"  {label:<22}{0:>6}"
    top = d["player"].value_counts(normalize=True).iloc[0]
    return (f"  {label:<22}{len(d):>6}{d['hit'].mean():>8.1%}{d['need'].mean():>9.1%}"
            f"{d['hit'].mean() - d['need'].mean():>+8.1%}{d['units'].sum():>9.1f}"
            f"{d['units'].mean():>+8.1%}{top:>7.0%}   {interval(d)}")


HEAD = (f"  {'':<22}{'picks':>6}{'hit':>8}{'needed':>9}{'gap':>8}{'units':>9}{'roi':>8}"
        f"{'top':>7}   hit less needed, 95%")


def main():
    d = pd.read_pickle(ROOT / "marketing" / ".cache" / "record.pkl")
    d = d[d["season"] == d["season"].max()].copy()
    d["hit"] = d["hit"].astype(float)
    p = d["price_american"].astype(float)
    d["need"] = np.where(p > 0, 100 / (p + 100), -p / (-p + 100))
    d["units"] = np.where(d["hit"] == 1, np.where(p > 0, p / 100, 100 / -p), -1.0)
    d["week"] = d["game_date"].dt.isocalendar().week.astype(int)
    print(f"{len(d):,} graded live picks, season {int(d['season'].max())}, "
          f"{d['game_date'].min().date()} to {d['game_date'].max().date()}")
    print("'top' is the share of the row's picks on its most-picked player.\n")

    print("By tier\n" + HEAD)
    for t in ["elite", "strong", "medium", "small"]:
        print(row(t, d[d["edge_tier"] == t]))
    print(row("every pick", d))
    print("\nBy market\n" + HEAD)
    for m, g in sorted(d.groupby("market_code"), key=lambda kv: -len(kv[1])):
        print(row(m, g))
    print("\nBy side\n" + HEAD)
    for s_, g in d.groupby("recommended_side"):
        print(row(s_, g))
    print("\nElite, by market\n" + HEAD)
    for m, g in sorted(d[d["edge_tier"] == "elite"].groupby("market_code"), key=lambda kv: -len(kv[1])):
        print(row(m, g))

    # Does a higher tier really do better than the one below it, week by week?
    wk = d.pivot_table(index="week", columns="edge_tier", values="hit", aggfunc="mean")
    print("\nWeeks in which a tier out-hit the tier below it")
    for a, b in (("elite", "strong"), ("strong", "medium"), ("medium", "small")):
        if a in wk and b in wk:
            both = wk[[a, b]].dropna()
            print(f"  {a} over {b}: {(both[a] > both[b]).sum()} of {len(both)} weeks")

    # Was our chance better than the price's own? The price's chance carries
    # the book's margin, so it reads a little high on both sides; that is
    # the handicap a bettor actually faces, and it is what we have to beat.
    q = d[d["win_prob"].notna()]
    y, ours, book = q["hit"].to_numpy(), q["win_prob"].clip(0.01, 0.99).to_numpy(), q["need"].to_numpy()
    print(f"\nThe chance we quoted against the chance the price implied, {len(q):,} picks")
    print(f"  {'':<20}{'Brier':>9}{'log loss':>10}{'mean quoted':>13}{'came true':>11}")
    for name, pr in (("ours", ours), ("the price's", book), ("a coin, 50%", np.full(len(y), 0.5))):
        print(f"  {name:<20}{S.brier(y, pr):>9.4f}{S.log_loss(y, pr):>10.4f}{pr.mean():>13.1%}{y.mean():>11.1%}")
    print(f"  skill over the price: {S.brier_skill(y, ours, book):+.2%} (above zero is better than the price)")

    print("\nDoes a quoted chance come true?")
    print(f"  {'quoted':<14}{'picks':>7}{'mean quoted':>13}{'came true':>11}{'needed':>9}")
    bins = pd.cut(q["win_prob"], [0, 0.5, 0.525, 0.55, 0.575, 0.6, 0.65, 1.0])
    for b, g in q.groupby(bins, observed=True):
        print(f"  {str(b):<14}{len(g):>7}{g['win_prob'].mean():>13.1%}{g['hit'].mean():>11.1%}"
              f"{g['need'].mean():>9.1%}")

    print("\nWeek by week, every pick, and the running total in units")
    run = 0.0
    for w, g in d.groupby("week"):
        run += g["units"].sum()
        e = g[g["edge_tier"] == "elite"]
        print(f"  week {w:>2}{len(g):>6}{g['hit'].mean():>8.1%}{g['need'].mean():>8.1%}"
              f"{g['units'].sum():>+8.1f}{run:>+9.1f}    elite {len(e):>3}"
              + (f"{e['hit'].mean():>7.1%}" if len(e) else ""))
    print("\nNothing was written.")


if __name__ == "__main__":
    main()
