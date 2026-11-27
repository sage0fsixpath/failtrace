"""MED's copies of the lab's artifact costs and discriminating artifacts must match the lab."""

from __future__ import annotations

from app.med.planner import ARTIFACT_COSTS, LAB_DISCRIMINATORS, MANUAL_DISCRIMINATORS
from failure_lab.scenarios import ARTIFACT_COSTS as LAB_COSTS
from failure_lab.scenarios import SCENARIOS


def test_costs_match_the_lab() -> None:
    assert ARTIFACT_COSTS == LAB_COSTS


def test_discriminators_match_the_lab_scenarios() -> None:
    scenarios = SCENARIOS.values() if isinstance(SCENARIOS, dict) else SCENARIOS
    lab: dict[str, set[str]] = {}
    for s in scenarios:
        if s.category != "unknown":
            lab.setdefault(s.category, set()).update(s.missing_evidence)
    assert {k: set(v) for k, v in LAB_DISCRIMINATORS.items()} == lab
    assert not set(MANUAL_DISCRIMINATORS) & set(lab)  # hand-written only where the lab has nothing
