from __future__ import annotations

from app.calibration.reliability import FEATURE_NAMES, ReliabilityModel
from baselines.pipeline import ABSTAIN, IncidentView, MethodOutput
from baselines.reliability_gate import ReliabilityGate, forced_answer
from failure_lab.generate import generate_incident
from ftdataset.build import build_record


class _Stub:
    """A base method with its own abstention threshold, to check that the gate disables it."""

    name, cites_evidence = "stub", True

    def __init__(self, answer: str) -> None:
        self.answer, self.tau = answer, 0.9

    def fit(self, train, validation) -> dict:
        return {}

    def predict(self, view: IncidentView) -> MethodOutput:
        predicted = self.answer if self.tau < 0.5 else ABSTAIN
        return MethodOutput(predicted, (self.answer,), frozenset(), 0.6, self.answer, 0.6, 0.2)


def _model(threshold: float) -> ReliabilityModel:
    n = len(FEATURE_NAMES)
    return ReliabilityModel("stub", FEATURE_NAMES, (0.0,) * n, (1.0,) * n, (0.0,) * n, 0.0, threshold, 0.1, "unit")


def _view() -> IncidentView:
    from baselines.pipeline import build_view

    return build_view(build_record(generate_incident("orders-api", "pool_exhaustion", 0)))


def test_forced_answer_disables_and_restores_threshold() -> None:
    stub = _Stub("db_pool_exhaustion")
    assert forced_answer(stub, _view()).predicted == "db_pool_exhaustion"
    assert stub.tau == 0.9  # restored afterwards


def test_gate_accepts_or_withholds_by_threshold() -> None:
    v = _view()
    accepted = ReliabilityGate(_Stub("db_pool_exhaustion"), _model(0.4)).predict(v)
    withheld = ReliabilityGate(_Stub("db_pool_exhaustion"), _model(0.9)).predict(v)
    assert accepted.predicted == "db_pool_exhaustion" and accepted.confidence == 0.5
    assert withheld.predicted == ABSTAIN and withheld.top_label == "db_pool_exhaustion"
    assert withheld.evidence == frozenset()
