"""FailTrace-MED: information gain, costs, updates and stopping."""

from __future__ import annotations

import pytest

from app.med.planner import (
    ARTIFACT_COSTS,
    CATEGORIES,
    DISCRIMINATORS,
    belief_from_ranking,
    cost_of,
    entropy,
    expected_information_gain,
    rank_requests,
    stop_reason,
    update,
)


def test_belief_uses_rank_hit_rates_and_sums_to_one() -> None:
    b = belief_from_ranking(["db_pool_exhaustion", "request_timeout"], [0.6, 0.2, 0.1])
    assert b["db_pool_exhaustion"] == pytest.approx(0.6) and b["request_timeout"] == pytest.approx(0.2)
    assert sum(b.values()) == pytest.approx(1.0) and set(b) == set(CATEGORIES)


def test_discriminating_artifact_has_the_highest_gain() -> None:
    b = belief_from_ranking(["db_pool_exhaustion", "request_timeout"], [0.45, 0.45])
    eig = {a: expected_information_gain(b, a) for a in ARTIFACT_COSTS}
    # pool metrics separate pool exhaustion from timeouts; memory usage separates neither
    assert eig["db_connection_metrics"] > eig["memory_usage"]
    assert all(v >= 0 for v in eig.values())


def test_observation_moves_belief_the_right_way() -> None:
    b = belief_from_ranking(["db_pool_exhaustion", "request_timeout"], [0.45, 0.45])
    yes = update(b, "pool_configuration", True)
    no = update(b, "pool_configuration", False)
    assert yes["db_pool_exhaustion"] > b["db_pool_exhaustion"] > no["db_pool_exhaustion"]
    assert entropy(yes) < entropy(b)


def test_cost_breaks_ties_and_no_request_asks_for_secrets() -> None:
    b = belief_from_ranking(["db_connection_refused", "network_failure"], [0.45, 0.45])
    ranked = rank_requests(b)
    assert ranked[0].utility >= ranked[-1].utility
    assert all(0.0 <= cost_of(a)[0] <= 1.0 for a in ARTIFACT_COSTS)
    assert "not values" in next(c for c in ranked if c.artifact == "environment_variable_presence").description
    for c in ranked:
        assert not any(w in c.description.lower() for w in ("password", "api key", "secret", "token"))
    assert {a for arts in DISCRIMINATORS.values() for a in arts} <= set(ARTIFACT_COSTS)


def test_stopping_conditions() -> None:
    sure = belief_from_ranking(["db_pool_exhaustion"], [0.95])
    assert "belief" in stop_reason(sure, rank_requests(sure), 0, 3)
    unsure = belief_from_ranking(["db_pool_exhaustion", "request_timeout"], [0.4, 0.4])
    assert stop_reason(unsure, rank_requests(unsure), 0, 3) is None
    assert "budget" in stop_reason(unsure, rank_requests(unsure), 3, 3)
    assert "gate" in stop_reason(unsure, rank_requests(unsure), 0, 3, accepted_by_gate=True)
