"""The grading job, run against a real database: which board does a pick come from?

A prop two books posted. One pulled it four days before the game and left a
better price behind. The other still had it on the last board before kickoff.
The record must carry the second, the old rule must still be reachable to
undo the change, and nothing may ever be written to the board history.

Needs the same restored database as the feature builder test:

    AUDIT_DATABASE_URL=postgresql://app:audit@127.0.0.1:55432/app \
        python -m pytest -q -s tests/integration/test_grading_db.py
"""

import json
import os
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

URL = os.getenv("AUDIT_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="needs AUDIT_DATABASE_URL, a restored database")

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "training"))

KICKOFF = "2025-11-09 18:00:00+00"
HISTORY = "SELECT md5(string_agg(h::text, ',' ORDER BY h.id, h.bookmaker_key)) FROM prop_edges_history h"
RECORD = ("SELECT md5(string_agg((to_jsonb(r) - 'graded_at')::text, ',' ORDER BY r.edge_id)) "
          "FROM prop_edge_results r")
PICK = ("SELECT line, price_american, edge_tier, hit, grading_policy FROM prop_edge_results "
        "WHERE player_id = :p AND game_date = '2025-11-09' AND market_code = 'recs'")


def test_the_record_takes_the_last_board_and_the_old_rule_can_put_it_back(capsys):
    import grade_edges as ge
    base = make_url(URL)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("DROP DATABASE IF EXISTS audit_grade"))
        c.execute(text(f'CREATE DATABASE audit_grade TEMPLATE "{base.database}"'))
    admin.dispose()
    eng = create_engine(base.set(database="audit_grade"))
    ge.DATABASE_URL = eng.url.render_as_string(hide_password=False)

    with eng.begin() as c:
        # The dump is older than the code: one column the job writes is not in it.
        for t in ("prop_edges_history", "prop_edge_results", "prop_edges"):
            c.execute(text(f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS win_prob_model double precision"))
        who = c.execute(text(
            "SELECT p.name, s.player_id, s.receptions FROM player_game_stats_app s "
            "JOIN players p ON p.external_id = s.player_id "
            "WHERE s.game_date = '2025-11-09' AND s.receptions >= 8 "
            "AND (SELECT COUNT(*) FROM players q WHERE lower(q.name) = lower(p.name)) = 1 "
            "ORDER BY p.name LIMIT 1")).one()
        for row in (
                {"id": 900001, "bookmaker_key": "pulled", "archived_at": "2025-11-05 12:00:00+00",
                 "line": 3.5, "price_american": 150, "expected_value": 0.5, "best_bet": True,
                 "edge_tier": "elite"},
                {"id": 900002, "bookmaker_key": "posted", "archived_at": "2025-11-09 15:00:00+00",
                 "line": 5.5, "price_american": -110, "expected_value": 0.02, "best_bet": False,
                 "edge_tier": "small"}):
            row.update(player_name=who.name, market_code="recs", commence_time=KICKOFF,
                       recommended_side="over")
            c.execute(text(
                "INSERT INTO prop_edges_history SELECT (jsonb_populate_record("
                "NULL::prop_edges_history, to_jsonb(h) || CAST(:patch AS jsonb))).* "
                "FROM prop_edges_history h LIMIT 1"), {"patch": json.dumps(row)})
        history = c.execute(text(HISTORY)).scalar()
        rows_before = c.execute(text("SELECT COUNT(*) FROM prop_edge_results")).scalar()

    def run(policy, *args):
        ge.POLICY = policy
        old, sys.argv = sys.argv, ["grade_edges.py", *args]
        try:
            ge.main()
        finally:
            sys.argv = old
        with eng.connect() as c:
            return (c.execute(text(PICK), {"p": who.player_id}).one_or_none(),
                    c.execute(text(RECORD)).scalar())

    # A dry run first: it says what would change and leaves no trace.
    ge.POLICY, argv = "last_board", sys.argv
    sys.argv = ["grade_edges.py", "--preview-policy"]
    ge.main()
    sys.argv = argv
    said = capsys.readouterr().out
    assert "Nothing was written" in said and "1 recorded pick(s) would change" in said, said
    with eng.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM prop_edge_results")).scalar() == rows_before
        assert c.execute(text("SELECT to_regclass('prop_edge_results_before_last_board')")).scalar() is None
        assert c.execute(text("SELECT COUNT(*) FROM information_schema.columns WHERE table_name = "
                              "'prop_edge_results' AND column_name = 'grading_policy'")).scalar() == 0

    pick, first = run("last_board")
    assert (pick.line, pick.price_american, pick.edge_tier, pick.hit, pick.grading_policy) == (
        5.5, -110, "small", True, "last_board")
    with eng.connect() as c:
        # The record as it stood is kept once, whole, and the history is untouched.
        assert c.execute(text("SELECT COUNT(*) FROM prop_edge_results_before_last_board")).scalar() == rows_before
        assert c.execute(text(HISTORY)).scalar() == history

    # Twice is the same as once.
    _, second = run("last_board")
    assert second == first

    # And the old rule still gives the old record.
    pick, _ = run("best_of_week")
    assert (pick.line, pick.price_american, pick.edge_tier, pick.grading_policy) == (
        3.5, 150, "elite", "best_of_week")
    with eng.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM prop_edge_results_before_last_board")).scalar() == rows_before
        assert c.execute(text(HISTORY)).scalar() == history
    eng.dispose()
