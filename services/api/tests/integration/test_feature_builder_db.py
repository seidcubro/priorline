"""The feature builder, run against a real database, asked two questions.

1. Does a feature row for a game use anything that happened after that game?
   Build the features. Then, in a copy of the database, delete everything
   after a cutoff date and build again. Every row for a game on or before the
   cutoff must come out exactly the same. A row that changes was reading the
   future.

2. Does a feature row for a game use what happened IN that game? In the cut
   copy, change the box score, snap counts and play data of the last week's
   games and build a third time. The rows for those games must not move: a
   row is what was known before kickoff.

It needs a restored copy of the database and takes several minutes, so it
does not run in CI. To run it:

    docker run -d --name priorline-audit -e POSTGRES_USER=app -e POSTGRES_PASSWORD=audit \
        -e POSTGRES_DB=app -p 127.0.0.1:55432:5432 postgres:16-alpine
    docker cp priorline.dump priorline-audit:/tmp/p.dump
    docker exec priorline-audit pg_restore -U app -d app --no-owner --no-privileges /tmp/p.dump
    AUDIT_DATABASE_URL=postgresql://app:audit@127.0.0.1:55432/app \
        python -m pytest -q -s tests/integration

It makes two more databases beside the one it is given (`audit_full`,
`audit_cut`) and drops them first if they are there. It never writes to the
one it is given. AUDIT_MARKETS and AUDIT_CUTOFF change what it builds.
"""

import datetime as dt
import json
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

URL = os.getenv("AUDIT_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="needs AUDIT_DATABASE_URL, a restored database")

MARKETS = [m for m in os.getenv("AUDIT_MARKETS", "rec_yds,rush_att,pass_yds,any_td").split(",") if m]
CUTOFF = dt.date.fromisoformat(os.getenv("AUDIT_CUTOFF", "2025-11-10"))
LOOKBACK = int(os.getenv("AUDIT_LOOKBACK", "8"))
STATS = ("targets", "receptions", "receiving_yards", "receiving_tds", "carries", "rushing_yards",
         "rushing_tds", "attempts", "completions", "passing_yards", "passing_tds")
VIEWS = ("team_offense_pass", "team_defense_rec", "team_defense_rec_rolling")


def copy_of(name):
    """A fresh copy of the given database under another name, and its engine."""
    base = make_url(URL)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {name}"))
        c.execute(text(f'CREATE DATABASE {name} TEMPLATE "{base.database}"'))
    admin.dispose()
    return create_engine(base.set(database=name))


def refresh(db):
    for v in VIEWS:
        db.execute(text(f"REFRESH MATERIALIZED VIEW {v}"))
    db.commit()


def cut(eng, day):
    """Remove everything that had not happened by the end of `day`."""
    with Session(eng) as db:
        later = "(SELECT game_id FROM nfl_games WHERE game_date > :d)"
        season, week = db.execute(text(
            "SELECT season, week FROM nfl_games WHERE game_date <= :d "
            "ORDER BY game_date DESC LIMIT 1"), {"d": day}).one()
        db.execute(text("DELETE FROM player_market_features"))
        db.execute(text("DELETE FROM player_game_stats_app WHERE game_date > :d"), {"d": day})
        for t in ("player_game_stats", "snap_counts", "ff_opportunity", "pbp_player_game"):
            db.execute(text(f"DELETE FROM {t} WHERE game_id IN {later}"), {"d": day})
        for t in ("injuries", "depth_charts"):
            db.execute(text(f"DELETE FROM {t} WHERE season > :s OR (season = :s AND week > :w)"),
                       {"s": season, "w": week})
        # The schedule stays, as it would have been known. What the later
        # games turned out to be does not.
        db.execute(text("DELETE FROM nfl_games WHERE game_date > :d"), {"d": day})
        db.commit()
        refresh(db)


def numeric_columns(db, table, skip):
    rows = db.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name = :t AND "
        "data_type IN ('integer', 'bigint', 'smallint', 'numeric', 'double precision', 'real')"),
        {"t": table}).all()
    return [r[0] for r in rows if r[0] not in skip]


def disturb(eng, since, day):
    """Change what happened in the games of the last week, and nothing before."""
    with Session(eng) as db:
        games = "(SELECT game_id FROM nfl_games WHERE game_date > :a AND game_date <= :b)"
        span = {"a": since, "b": day}
        sets = ", ".join(f"{c} = COALESCE({c}, 0) + 7" for c in STATS)
        n = db.execute(text(f"UPDATE player_game_stats_app SET {sets} "
                            "WHERE game_date > :a AND game_date <= :b"), span).rowcount
        db.execute(text(f"UPDATE snap_counts SET offense_pct = 0.97 WHERE game_id IN {games}"), span)
        for t in ("ff_opportunity", "pbp_player_game"):
            cols = numeric_columns(db, t, ("season", "week"))
            sets = ", ".join(f"{c} = COALESCE({c}, 0) + 3" for c in cols)
            db.execute(text(f"UPDATE {t} SET {sets} WHERE game_id IN {games}"), span)
        db.execute(text("DELETE FROM player_market_features"))
        db.commit()
        refresh(db)
        return n


def build(eng, market):
    from app.routes import jobs
    with Session(eng) as db:
        jobs.build_features(market_code=market, lookback=LOOKBACK, db=db)


def rows(eng, market, first=None, last=None):
    """Every feature row for games that were played, as plain values."""
    with Session(eng) as db:
        got = db.execute(text(
            "SELECT f.player_id, f.as_of_game_date, f.opponent, f.team, f.mean, f.stddev, "
            "f.weighted_mean, f.trend, f.aux_mean, f.aux_trend, f.extra_features "
            "FROM player_market_features f JOIN prop_markets m ON m.id = f.market_id "
            "JOIN player_game_stats_app s ON s.player_id = f.player_id "
            "AND s.game_date = f.as_of_game_date AND s.opponent = f.opponent "
            "WHERE m.code = :m AND f.lookback = :l AND f.as_of_game_date <= :last "
            "AND f.as_of_game_date > :first"),
            {"m": market, "l": LOOKBACK, "last": last or dt.date.max,
             "first": first or dt.date.min}).mappings().all()
    out = {}
    for r in got:
        extra = r["extra_features"]
        extra = json.loads(extra) if isinstance(extra, str) else dict(extra or {})
        flat = {k: r[k] for k in ("team", "mean", "stddev", "weighted_mean", "trend",
                                  "aux_mean", "aux_trend")}
        flat.update(extra)
        out[(r["player_id"], r["as_of_game_date"], r["opponent"])] = flat
    return out


def differences(a, b):
    """Which features differ between two builds of the same rows, how often,
    and one example of each."""
    found = {}
    for key in a.keys() | b.keys():
        ra, rb = a.get(key), b.get(key)
        if ra is None or rb is None:
            found.setdefault("(row only in one build)", []).append((key, ra is not None, rb is not None))
            continue
        for name in ra.keys() | rb.keys():
            x, y = ra.get(name), rb.get(name)
            same = x == y or (isinstance(x, (int, float)) and isinstance(y, (int, float))
                              and abs(float(x) - float(y)) <= 1e-9 * max(1.0, abs(float(x))))
            if not same:
                found.setdefault(name, []).append((key, x, y))
    return found


def say(title, found, total):
    print(f"\n{title}: {total:,} rows compared")
    if not found:
        print("  identical")
    for name, hits in sorted(found.items(), key=lambda kv: -len(kv[1])):
        key, x, y = hits[0]
        print(f"  {name:<34}{len(hits):>7,} rows   e.g. {key[0]} {key[1]} vs {key[2]}: {x} -> {y}")


@pytest.fixture(scope="module")
def builds():
    full, cut_eng = copy_of("audit_full"), copy_of("audit_cut")
    with Session(full) as db:
        db.execute(text("DELETE FROM player_market_features"))
        db.commit()
    cut(cut_eng, CUTOFF)
    out = {"full": {}, "cut": {}, "disturbed": {}}
    for m in MARKETS:
        build(full, m)
        build(cut_eng, m)
        out["full"][m] = rows(full, m, last=CUTOFF)
        out["cut"][m] = rows(cut_eng, m, last=CUTOFF)
    since = CUTOFF - dt.timedelta(days=7)
    assert disturb(cut_eng, since, CUTOFF) > 0, "no games in the week before the cutoff"
    for m in MARKETS:
        build(cut_eng, m)
        out["disturbed"][m] = rows(cut_eng, m, first=since, last=CUTOFF)
    out["since"] = since
    # And the check on the check: rewrite the week BEFORE, which every row of
    # the last week is built from. If that changes nothing either, the two
    # tests above could not have failed and prove nothing.
    disturb(cut_eng, since - dt.timedelta(days=7), since)
    build(cut_eng, MARKETS[0])
    out["control"] = rows(cut_eng, MARKETS[0], first=since, last=CUTOFF)
    full.dispose()
    cut_eng.dispose()
    return out


@pytest.mark.parametrize("market", MARKETS)
def test_a_row_does_not_change_when_everything_after_its_game_is_removed(builds, market):
    a, b = builds["full"][market], builds["cut"][market]
    assert len(a) > 1000, f"only {len(a)} rows: not a real test"
    found = differences(a, b)
    say(f"{market}: full history against history cut at {CUTOFF}", found, len(a))
    assert not found, {k: len(v) for k, v in found.items()}


@pytest.mark.parametrize("market", MARKETS)
def test_a_row_does_not_change_when_its_own_game_is_rewritten(builds, market):
    since = builds["since"]
    before = {k: v for k, v in builds["cut"][market].items() if k[1] > since}
    after = builds["disturbed"][market]
    assert len(before) >= 20, f"only {len(before)} rows in the last week: not a real test"
    found = differences(before, after)
    say(f"{market}: the last week's games as played against the same games rewritten",
        found, len(before))
    assert not found, {k: len(v) for k, v in found.items()}


def test_the_comparison_can_fail(builds):
    """The same comparison, pointed at something that must differ."""
    m, since = MARKETS[0], builds["since"]
    before = {k: v for k, v in builds["cut"][m].items() if k[1] > since}
    found = differences(before, builds["control"])
    changed = {key for hits in found.values() for key, *_ in hits}
    print()
    print(f"{m}: the last week's rows after the week before them is rewritten: "
          f"{len(changed):,} of {len(before):,} rows changed, in {len(found)} features")
    assert len(changed) > 0.5 * len(before), "rewriting the games a row is built from changed nothing"


def test_the_label_job_writes_only_what_changed_and_puts_back_what_was_wrong():
    from app.routes import jobs
    eng = copy_of("audit_labels")
    market = MARKETS[0]
    state = text(
        "SELECT md5(string_agg(f.id::text || ':' || COALESCE(f.label_actual::text, '-'), ',' "
        "ORDER BY f.id)) FROM player_market_features f JOIN prop_markets m ON m.id = f.market_id "
        "WHERE m.code = :m")
    some = ("SELECT f.id FROM player_market_features f JOIN prop_markets m ON m.id = f.market_id "
            "WHERE m.code = :m AND f.label_actual IS NOT NULL ORDER BY f.id {way} LIMIT {n}")
    with Session(eng) as db:
        jobs.attach_labels(market_code=market, db=db)
        right = db.execute(state, {"m": market}).scalar()
        assert jobs.attach_labels(market_code=market, db=db)["updated"] == 0
        db.execute(text("UPDATE player_market_features SET label_actual = NULL WHERE id IN ("
                        + some.format(way="ASC", n=300) + ")"), {"m": market})
        db.execute(text("UPDATE player_market_features SET label_actual = label_actual + 11 "
                        "WHERE id IN (" + some.format(way="DESC", n=7) + ")"), {"m": market})
        db.commit()
        assert jobs.attach_labels(market_code=market, db=db)["updated"] == 307
        assert db.execute(state, {"m": market}).scalar() == right
        assert jobs.attach_labels(market_code=market, db=db)["updated"] == 0
    eng.dispose()
