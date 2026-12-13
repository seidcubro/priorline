"""Elite goes to the rows we give the best chance, and the board keeps its counts."""

import gap_tier as g


def test_elite_moves_to_the_best_chance_and_counts_hold():
    tiers = ["elite", "strong", "small", "small", "medium", "small"]
    chance = [0.52, 0.70, 0.66, None, 0.61, 0.90]
    ok = [True, True, True, True, True, False]          # the 0.90 row may not be ranked
    out = g.elite_by_chance(tiers, chance, ok)
    assert out == ["small", "elite", "small", "small", "medium", "small"]
    cut = g.recut_by_price(out, [0.5, 0.6, 0.7, 0.5, 0.55, 0.5], ok)
    assert cut[1] == "elite" and cut.count("elite") == 1 and cut.count("medium") == 1


def test_nothing_moves_without_an_elite_and_a_tie_stays_put():
    assert g.elite_by_chance(["small", "strong"], [0.9, 0.8], [True, True]) == ["small", "strong"]
    assert g.elite_by_chance(["elite", "small"], [0.6, 0.6], [True, True]) == ["elite", "small"]
