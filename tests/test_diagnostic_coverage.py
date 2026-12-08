"""Diagnostic Coverage report: per-category counts, interval-based status, shared blind spots."""

from __future__ import annotations

from diagnostic_coverage import per_category, status, summarize


def _p(gold, pred, subset="standard"):
    return {"gold": gold, "predicted": pred, "subset": subset}


def test_per_category_counts_and_status() -> None:
    preds = ([_p("dns", "dns")] * 40 + [_p("dns", "network")] * 2
             + [_p("env", "config")] * 8 + [_p("env", "abstain")] * 2
             + [_p("abstain", "abstain")] * 5 + [_p("abstain", "dns")] * 5
             + [_p("dns", "network", subset="multi_fault")] * 50)  # other subsets ignored
    rows = per_category(preds)
    assert rows["dns"]["n"] == 42 and rows["dns"]["status"] == "covered"
    env = rows["env"]
    assert (env["correct"], env["wrong"], env["abstained"]) == (0, 8, 2)
    assert env["status"] == "blind spot" and env["top_wrong"] == ("config", 8)
    assert rows["abstain"]["correct"] == 5 and rows["abstain"]["abstained"] == 0  # abstaining is right here
    assert rows["abstain"]["status"] == "partial"  # 5/10: interval straddles both thresholds


def test_status_uses_interval_not_point() -> None:
    assert status((0.80, 1.0)) == "covered"
    assert status((0.79, 1.0)) == "partial"  # 3/3 correct is not "covered" on so little data
    assert status((0.0, 0.49)) == "blind spot"


def test_shared_blind_spot_needs_every_diagnoser() -> None:
    blind = {"accuracy": 0.1, "status": "blind spot"}
    ok = {"accuracy": 0.9, "status": "covered"}
    s = summarize({"a": {"env": blind, "dns": blind}, "b": {"env": blind, "dns": ok}})
    assert s["env"]["shared_blind_spot"] and not s["dns"]["shared_blind_spot"]
    assert s["dns"]["best"] == "b"
