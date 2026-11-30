"""The parts of the feature job that can be checked without a database."""

from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app.routes import jobs


def row(name, pos="QB", team="BUF"):
    return {"external_id": name + team, "name": name, "position": pos, "team": team}


def test_one_exact_name_among_partial_matches_is_taken():
    rows = [row("Josh Allen"), row("Josh Allenby", "WR", "NYJ")]
    assert jobs._pick_player(rows, " josh allen ")["team"] == "BUF"
    assert jobs._pick_player([row("Puka Nacua", "WR", "LA")], "nacua")["name"] == "Puka Nacua"


def test_two_players_with_the_same_name_are_refused_not_guessed():
    rows = [row("Josh Allen"), row("Josh Allen", "LB", "JAX")]
    with pytest.raises(HTTPException) as err:
        jobs._pick_player(rows, "Josh Allen")
    assert err.value.status_code == 409 and len(err.value.detail["matches"]) == 2
    assert "team=" in err.value.detail["error"]


def test_a_partial_name_that_fits_several_is_refused_and_no_match_is_404():
    with pytest.raises(HTTPException) as err:
        jobs._pick_player([row("A.J. Brown", "WR", "PHI"), row("Chase Brown", "RB", "CIN")], "brown")
    assert err.value.status_code == 409
    with pytest.raises(HTTPException) as err:
        jobs._pick_player([], "nobody")
    assert err.value.status_code == 404


def test_a_game_he_barely_played_is_left_out_of_the_window_and_an_unknown_one_kept():
    assert jobs._counts_for_window({"snap_pct": None}, "RB")
    assert jobs._counts_for_window({"snap_pct": 0.25}, "RB")
    assert not jobs._counts_for_window({"snap_pct": 0.25}, "QB")
    assert not jobs._counts_for_window({"snap_pct": 0.10}, "WR")
    assert jobs._counts_for_window({"snap_pct": "not a number"}, "WR")


def test_the_serving_row_is_for_a_game_still_to_come_on_his_current_team():
    today = date.today()
    last = {"game_date": today - timedelta(days=7), "team": "DET", "opponent": "GB",
            "season": 2000, "y": 55.0, "week": 3, "season_type": "POST"}
    schedule = {"DET": [(today + timedelta(days=1), "MIN")],
                "CHI": [(today - timedelta(days=1), "GB"), (today + timedelta(days=2), "DAL")]}
    # Traded: the next game is his new club's, and a game already played is skipped.
    out = jobs._append_serving_game("p1", [last], schedule, {"p1": "CHI"})
    new = out[-1]
    assert len(out) == 2 and new["_serving"] and new["team"] == "CHI" and new["opponent"] == "DAL"
    assert new["y"] == 0.0 and new["season_type"] == "REG" and new["week"] is None
    when = today + timedelta(days=2)
    assert new["season"] == (when.year if when.month >= 3 else when.year - 1)
    assert last["team"] == "DET" and "_serving" not in last
    # Nothing ahead of him: no row.
    assert jobs._append_serving_game("p2", [last], {"DET": [(today - timedelta(days=1), "MIN")]}, {}) == [last]
