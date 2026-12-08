"""Failure Collision Engine (confusion slice): pair detection, thresholds, groups, intervals."""

from __future__ import annotations

from collisions import confusions, groups, wilson


def _p(gold, pred, subset="standard"):
    return {"gold": gold, "predicted": pred, "subset": subset}


def test_pairs_need_rate_and_count_and_ignore_abstention() -> None:
    preds = ([_p("dns", "network")] * 6 + [_p("dns", "dns")] * 4 + [_p("dns", "abstain")] * 5
             + [_p("pool", "timeout")] * 2 + [_p("pool", "pool")] * 8  # 2 < MIN_COUNT: not a collision
             + [_p("dns", "network", subset="multi_fault")] * 9)  # other subsets are ignored
    pairs = confusions(preds)
    assert [(p["cause"], p["confused_with"], p["count"], p["of"]) for p in pairs] == [("dns", "network", 6, 15)]
    assert pairs[0]["missed_rate"] == round(5 / 15, 4)
    lo, hi = pairs[0]["ci95"]
    assert lo < 6 / 15 < hi


def test_groups_join_chains_and_wilson_bounds() -> None:
    assert groups([("a", "b"), ("b", "c"), ("x", "y")]) == [["a", "b", "c"], ["x", "y"]]
    assert wilson(0, 10)[0] == 0.0 and wilson(10, 10)[1] == 1.0 and wilson(0, 0) == (0.0, 0.0)
