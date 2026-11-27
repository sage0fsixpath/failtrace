from __future__ import annotations

import pytest

from metrics.rca_metrics import (
    ABSTAIN,
    Prediction,
    accuracy,
    bootstrap_ci,
    evidence_prf,
    incomplete_metrics,
    macro_f1,
    multi_fault_metrics,
    per_class_prf,
    selective,
    top_k_accuracy,
)


def P(gold: str, pred: str, ranked=(), ge=(), pe=()) -> Prediction:  # noqa: N802
    return Prediction("i", gold, pred, tuple(ranked), frozenset(ge), frozenset(pe))


ROWS = [
    P("a", "a", ["a", "b"], ["E1", "E2"], ["E1"]),
    P("a", "b", ["b", "a"], ["E1"], ["E3"]),
    P("b", ABSTAIN, ["b"], ["E5"], []),
    P(ABSTAIN, ABSTAIN),
]


def test_accuracy_and_topk() -> None:
    assert accuracy(ROWS) == 0.5
    # Top-k scores the ranking even when the system abstained, so top-1 can exceed accuracy:
    # row 3 abstained but ranked the gold 'b' first.
    assert top_k_accuracy(ROWS, 1) == 0.75
    assert top_k_accuracy(ROWS, 2) == 1.0


def test_macro_f1_over_gold_classes() -> None:
    prf = per_class_prf(ROWS)
    assert prf["a"]["precision"] == 1.0 and prf["a"]["recall"] == 0.5
    assert prf["b"]["f1"] == 0.0
    assert prf[ABSTAIN]["precision"] == 0.5 and prf[ABSTAIN]["recall"] == 1.0
    expected = (2 / 3 + 0 + 2 / 3) / 3
    assert macro_f1(ROWS) == pytest.approx(expected)


def test_evidence_prf_ignores_no_fault_rows() -> None:
    e = evidence_prf(ROWS)
    assert e["precision"] == pytest.approx(1 / 2)  # E1 right, E3 wrong
    assert e["recall"] == pytest.approx(1 / 4)  # of E1, E2, E1, E5


def test_selective_metrics() -> None:
    s = selective(ROWS)
    assert s["fault_incidents"] == 3
    assert s["coverage"] == pytest.approx(2 / 3)
    assert s["selective_accuracy"] == 0.5
    assert s["healthy_abstention_rate"] == 1.0


def test_multi_fault_metrics() -> None:
    rows = [
        Prediction("m1", "a", "a", ("a", "b"), frozenset(), frozenset(), "multi_fault", ("a", "b")),
        Prediction("m2", "a", "b", ("b", "c"), frozenset(), frozenset(), "multi_fault", ("a", "b")),
        Prediction("m3", "a", ABSTAIN, (), frozenset(), frozenset(), "multi_fault", ("a", "b")),
    ]
    m = multi_fault_metrics(rows)
    assert m["primary_accuracy"] == pytest.approx(1 / 3)
    assert m["any_cause_hit"] == pytest.approx(2 / 3)
    assert m["both_causes_in_top3"] == pytest.approx(1 / 3)
    assert m["abstention_rate"] == pytest.approx(1 / 3)
    assert multi_fault_metrics([]) == {"n": 0}


def test_incomplete_metrics() -> None:
    rows = [
        Prediction("i1", ABSTAIN, ABSTAIN, (), frozenset(), frozenset(), "incomplete", ("a",)),
        Prediction("i2", ABSTAIN, "a", ("a",), frozenset(), frozenset(), "incomplete", ("a",)),
        Prediction("i3", ABSTAIN, "b", ("b",), frozenset(), frozenset(), "incomplete", ("a",)),
        Prediction("i4", ABSTAIN, ABSTAIN, (), frozenset(), frozenset(), "incomplete", ("a",)),
    ]
    m = incomplete_metrics(rows)
    assert m["abstention_rate"] == 0.5 and m["unsupported_diagnosis_rate"] == 0.5
    assert m["unsupported_but_matches_hidden_cause"] == 0.5


def test_aurc_rewards_ranking_correct_answers_first() -> None:
    from metrics.rca_metrics import aurc, risk_coverage_curve

    correct = [True, True, False, False]
    good = aurc([0.9, 0.8, 0.2, 0.1], correct, n_total=4)
    bad = aurc([0.1, 0.2, 0.8, 0.9], correct, n_total=4)
    assert good < bad
    assert good == pytest.approx((0 + 0 + 1 / 3 + 2 / 4) / 4)
    # incidents the method never answers shrink coverage, not risk
    assert aurc([0.9], [True], n_total=10) == 0.0
    curve = risk_coverage_curve([0.9, 0.8, 0.2, 0.1], correct, n_total=8, points=2)
    assert curve == [{"coverage": 0.25, "risk": 0.0}, {"coverage": 0.5, "risk": 0.5}]
    assert aurc([], [], 5) == 0.0 and risk_coverage_curve([], [], 5) == []


def test_bootstrap_ci_brackets_estimate() -> None:
    rows = ROWS * 10
    lo, hi = bootstrap_ci(rows, accuracy, n=500)
    assert lo <= accuracy(rows) <= hi
    assert bootstrap_ci([], accuracy) == (0.0, 0.0)
