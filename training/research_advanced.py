"""Tracking and charting numbers, and whether a model that knows the situation
can pick its spots in each market.

Two things at once, because they answer the same question: what else can each
market be given.

    more numbers   Next Gen Stats (separation, cushion, air yards share, yards
                   after catch over expected; rushing yards over expected, how
                   often the box is stacked, time to the line; time to throw,
                   aggressiveness, air yards to the sticks) and Pro Football
                   Reference charting (yards before and after contact, broken
                   tackles, drops, bad throws, pressure and blitz rates, and
                   for defences missed tackles, yards a target and pressures).
                   Every one is his last four games before the game predicted.
                   Yards before contact is also taken for the whole backfield,
                   which is as close as free data gets to grading a line.
    the situation  who is out on his line, among his receivers and across from
                   him, who starts at quarterback and whether that changed, the
                   spread and total, rest, his snaps

For each group of markets a model learns "did it go over" three ways: from the
line, the price and our own number alone; with the situation added; and with
the tracking numbers on top. Each is read where it is most sure, with game
weeks held out and then one whole season predicting the other. A set of
numbers earns its place only where the sure picks beat their price both ways.

    python lab/training/research_advanced.py
"""

from __future__ import annotations

import sys
import warnings

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import research_football as F
import research_situations as S

warnings.filterwarnings("ignore")
C = F.CACHE
GROUPS = {"rushing": ("rush_att", "rush_yds"), "receiving": ("recs", "rec_yds"),
          "passing": ("pass_yds", "pass_td", "pass_att", "pass_completions")}
NGS = {"receiving": ["avg_cushion", "avg_separation", "avg_intended_air_yards",
                     "percent_share_of_intended_air_yards", "catch_percentage",
                     "avg_yac_above_expectation"],
       "rushing": ["efficiency", "percent_attempts_gte_eight_defenders", "avg_time_to_los",
                   "rush_yards_over_expected_per_att", "rush_pct_over_expected"],
       "passing": ["avg_time_to_throw", "avg_intended_air_yards", "aggressiveness",
                   "avg_air_yards_to_sticks", "completion_percentage_above_expectation"]}


def asof(j, tab, key, cols, prefix):
    """Each prop gets the mean of the player's (or team's) last four rows
    strictly before its week."""
    tab = tab.dropna(subset=[key]).copy()
    tab["t"] = tab["season"].astype(int) * 100 + tab["week"].astype(int)
    tab = tab.sort_values([key, "t"])
    roll = tab.groupby(key)[cols].transform(lambda v: v.rolling(4, min_periods=1).mean())
    roll.columns = [prefix + c for c in cols]
    tab = pd.concat([tab[[key, "t"]], roll], axis=1).sort_values("t")
    j = j.sort_values("t")
    out = pd.merge_asof(j, tab, on="t", by=key, allow_exact_matches=False,
                        tolerance=120)
    return out


def enrich(j):
    j = j.copy()
    j["t"] = j["season"].astype(int) * 100 + j["week"].astype(int)
    for kind, cols in NGS.items():
        n = pd.read_csv(C / f"ngs_{kind}.csv.gz", low_memory=False)
        n = n[(n["season_type"] == "REG") & (n["week"] > 0)].rename(
            columns={"player_gsis_id": "gsis"})
        j = asof(j, n[["gsis", "season", "week"] + cols], "gsis", cols, f"ngs_{kind[:3]}_")
    adv = {k: pd.concat([pd.read_csv(C / f"adv_{k}_{s}.csv", low_memory=False)
                         for s in (2024, 2025, 2026)]) for k in ("pass", "rush", "rec", "def")}
    for k in adv:
        adv[k] = adv[k][adv[k]["game_type"] == "REG"].rename(columns={"pfr_player_id": "pfr"})
    r = adv["rush"].copy()
    r["bt_car"] = r["rushing_broken_tackles"] / r["carries"].clip(lower=1)
    rcols = ["rushing_yards_before_contact_avg", "rushing_yards_after_contact_avg", "bt_car"]
    j = asof(j, r[["pfr", "season", "week"] + rcols], "pfr", rcols, "pfr_")
    c = adv["rec"]
    ccols = ["receiving_drop_pct", "receiving_rat", "receiving_broken_tackles"]
    j = asof(j, c[["pfr", "season", "week"] + ccols], "pfr", ccols, "pfr_")
    p = adv["pass"]
    pcols = ["passing_bad_throw_pct", "times_pressured_pct", "times_blitzed", "times_sacked",
             "passing_drop_pct"]
    j = asof(j, p[["pfr", "season", "week"] + pcols], "pfr", pcols, "pfr_")
    # the backfield's yards before contact: the line, as near as free data gets
    r["ybc"] = r["rushing_yards_before_contact"]
    tm = r.groupby(["team", "season", "week"]).agg(ybc=("ybc", "sum"), car=("carries", "sum")) \
          .reset_index()
    tm["line_ybc"] = tm["ybc"] / tm["car"].clip(lower=1)
    tm["posteam"] = tm["team"].replace({"LAR": "LA"})
    j = asof(j, tm[["posteam", "season", "week", "line_ybc"]], "posteam", ["line_ybc"], "tm_")
    # what the defence across from him has given up
    d = adv["def"]
    dd = d.groupby(["team", "season", "week"]).agg(
        tgt=("def_targets", "sum"), cmp=("def_completions_allowed", "sum"),
        yds=("def_yards_allowed", "sum"), yac=("def_yards_after_catch", "sum"),
        mt=("def_missed_tackles", "sum"), tk=("def_tackles_combined", "sum"),
        pr=("def_pressures", "sum"), bl=("def_times_blitzed", "sum")).reset_index()
    dd["opp_ypt"] = dd["yds"] / dd["tgt"].clip(lower=1)
    dd["opp_cmp"] = dd["cmp"] / dd["tgt"].clip(lower=1)
    dd["opp_yac_cmp"] = dd["yac"] / dd["cmp"].clip(lower=1)
    dd["opp_missed"] = dd["mt"] / (dd["mt"] + dd["tk"]).clip(lower=1)
    dd["opp_pressures"], dd["opp_blitzes"] = dd["pr"], dd["bl"]
    dd["defteam"] = dd["team"].replace({"LAR": "LA"})
    dcols = ["opp_ypt", "opp_cmp", "opp_yac_cmp", "opp_missed", "opp_pressures", "opp_blitzes"]
    j = asof(j, dd[["defteam", "season", "week"] + dcols], "defteam", dcols, "d_")
    # and the run defence: yards before contact it allows
    ro = r.groupby(["opponent", "season", "week"]).agg(ybc=("ybc", "sum"),
                                                       car=("carries", "sum")).reset_index()
    ro["opp_ybc"] = ro["ybc"] / ro["car"].clip(lower=1)
    ro["defteam"] = ro["opponent"].replace({"LAR": "LA"})
    j = asof(j, ro[["defteam", "season", "week", "opp_ybc"]], "defteam", ["opp_ybc"], "d_")
    return j


def starters(j):
    cols = ["game_id", "game_date", "posteam", "defteam", "passer_player_id", "pass_attempt",
            "play_id", "season_type"]
    d = pd.concat([pd.read_csv(C / f"pbp_{s}.csv.gz", usecols=cols, low_memory=False)
                   for s in (2024, 2025, 2026)])
    d = d[d["season_type"] == "REG"]
    opp = d.dropna(subset=["posteam", "defteam"]).drop_duplicates(["game_id", "posteam"])[
        ["game_id", "posteam", "defteam"]]
    p = d[(d["pass_attempt"] == 1) & d["passer_player_id"].notna()]
    st = p.sort_values(["game_date", "game_id", "play_id"]).drop_duplicates(
        ["game_id", "posteam"])[["game_id", "game_date", "posteam", "passer_player_id"]]
    st["new_starter"] = (st["passer_player_id"]
                         != st.groupby("posteam")["passer_player_id"].shift(1)).astype(int)
    return j.merge(opp, on=["game_id", "posteam"], how="left") \
            .merge(st[["game_id", "posteam", "new_starter"]], on=["game_id", "posteam"],
                   how="left")


def frame():
    j = starters(S.props())
    j = j[j["season"] >= 2025]
    j = enrich(j)
    j["proj_gap"] = (j["projection"] - j["line"]) / j["line"].clip(lower=0.5)
    j["we_over"] = (j["recommended_side"] == "over").astype(int)
    j["p_over_ours"] = np.where(j["we_over"] == 1, j["win_prob"], 1 - j["win_prob"].astype(float))
    j["p_over_ours"] = j["p_over_ours"].astype(float)
    for m in S.MARKETS:
        j[f"is_{m}"] = (j["market_code"] == m).astype(int)
    for p in ("QB", "RB", "WR", "TE"):
        j[f"pos_{p}"] = (j["position"] == p).astype(int)
    j["snap_trend"] = j["sn_last"] - j["sn_prev"]
    j["short_and_db"] = ((j["ol_out"] >= 1) & (j["opp_db_out"] >= 1)).astype(int)
    return j


BASE = ["line", "need_o", "need_u", "proj_gap", "we_over", "p_over_ours"] + \
       [f"is_{m}" for m in S.MARKETS] + [f"pos_{p}" for p in ("QB", "RB", "WR", "TE")]
SITU = ["ol_out", "wr_out", "te_out", "rb_out", "opp_db_out", "opp_dl_out", "opp_lb_out",
        "short_and_db", "fav", "total_line", "implied", "home", "indoor", "wind", "rest",
        "q_main", "q_new", "q_share", "new_starter", "week", "sn_last", "sn_4", "snap_trend",
        "back", "o_neutral_8", "o_plays_8", "d_plays_6", "d_pass_oe_6", "o_pass_oe_8",
        "d_rush_epa_6", "d_pass_epa_6", "o_epa_8", "d_epa_6", "o_ppd_8", "d_press_6",
        "o_press_8", "d_adot_6", "d_cpoe_6"]


def fit(tr, cols):
    a = HistGradientBoostingClassifier(max_depth=3, learning_rate=0.04, max_iter=200,
                                       min_samples_leaf=40, l2_regularization=2.0,
                                       random_state=0).fit(tr[cols], tr["over"])
    b = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                      LogisticRegression(C=0.05, max_iter=500)).fit(tr[cols], tr["over"])
    return lambda x: (a.predict_proba(x[cols])[:, 1] + b.predict_proba(x[cols])[:, 1]) / 2


def held(g, cols, folds=6):
    wk = g["season"].astype(int) * 100 + g["week"].astype(int)
    hands = pd.Series(sorted(wk.unique())).sample(frac=1, random_state=3).reset_index(drop=True)
    fold = wk.map({w: i % folds for i, w in hands.items()})
    out = []
    for f in range(folds):
        te = g[fold == f].copy()
        te["p"] = fit(g[fold != f], cols)(te)
        out.append(te)
    return pd.concat(out)


def across(g, cols):
    out = []
    for a, b in ((2025, 2026), (2026, 2025)):
        te = g[g["season"] == b].copy()
        te["p"] = fit(g[g["season"] == a], cols)(te)
        out.append(te)
    return pd.concat(out)


def read(o, label):
    o = o.copy()
    o["conf"] = np.maximum(o["p"], 1 - o["p"])
    side_over = o["p"] > 0.5
    o["right"] = np.where(side_over, o["over"], 1 - o["over"])
    o["need_side"] = np.where(side_over, o["need_o"], o["need_u"])
    parts = []
    for name, q in (("all", 0.0), ("surest 30%", 0.7), ("surest 15%", 0.85)):
        x = o[o["conf"] >= o["conf"].quantile(q)]
        by = " ".join(f"{int(s)}: {v['right'].mean():.1%}/{len(v)}" for s, v in x.groupby("season"))
        parts.append(f"{name} {x['right'].mean():.1%} v {x['need_side'].mean():.1%} [{by}]")
    print(f"      {label}: " + " | ".join(parts))
    return o


def main():
    j = frame()
    adv = [c for c in j.columns if c.startswith(("ngs_", "pfr_", "tm_", "d_opp"))]
    print(f"{len(j):,} props; {len(BASE)} basic, {len(SITU)} situation, {len(adv)} tracking "
          "and charting numbers")
    cover = j[adv].notna().mean().sort_values()
    print("  thinnest coverage: " + ", ".join(f"{c} {v:.0%}" for c, v in cover.head(4).items()))
    keep = {}
    for group, markets in GROUPS.items():
        g = j[j["market_code"].isin(markets)]
        print(f"\n{group.upper()}: {len(g):,} props")
        for label, cols in (("line, price and our number", BASE),
                            ("with the situation", BASE + SITU),
                            ("with tracking and charting too", BASE + SITU + adv)):
            print(f"    {label} ({len(cols)} features)")
            o = read(held(g, cols), "weeks held out   ")
            read(across(g, cols), "season on season")
            keep[(group, label)] = o
        o = keep[(group, "with the situation")]
        o["conf"] = np.maximum(o["p"], 1 - o["p"])
        o.to_pickle(C / f"situ_model_{group}.pkl")
        for m in markets:
            x = o[o["market_code"] == m]
            if len(x) >= 300:
                read(x, f"with the situation, {m} only")
    j.to_pickle(C / "advanced.pkl")


if __name__ == "__main__":
    sys.exit(main())
