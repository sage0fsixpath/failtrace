"""Wrap any evaluated method with the product's reliability gate (app.calibration.reliability).

The base method is asked for its best answer without its own abstention threshold. The gate then
estimates P(correct) from evidence-structure features and abstains below the calibrated threshold.
"""

from __future__ import annotations

import re

from app.calibration.reliability import ReliabilityModel, extract_features
from app.events.untrusted import is_injection_suspected
from baselines.classical import event_text
from baselines.pipeline import ABSTAIN, IncidentView, Method, MethodOutput


def forced_answer(method: Method, view: IncidentView) -> MethodOutput:
    """The base method's answer with its own abstention threshold disabled (rule abstention is kept:
    a rule method that matched nothing has no answer to gate)."""
    saved = getattr(method, "tau", None)
    if saved is not None:
        method.tau = 0.0  # type: ignore[attr-defined]
    try:
        return method.predict(view)
    finally:
        if saved is not None:
            method.tau = saved  # type: ignore[attr-defined]


_TOKEN = re.compile(r"(?u)\b[\w.]+\b")


def unseen_token_fraction(method: Method, view: IncidentView) -> float:
    """Share of tokens in the error-level evidence that the method's vectorizer never saw in training.
    A direct, label-free signal of vocabulary / exception-variant shift. 0 when there is no error text."""
    vec = getattr(method, "vec", None)
    if vec is None:
        raise ValueError(f"{method.name} has no training vocabulary")
    vocab = {t for t in vec.vocabulary_ if " " not in t}
    tokens = [t.lower() for e in view.shown if e.severity in ("ERROR", "CRITICAL") and not is_injection_suspected(e)
              for t in _TOKEN.findall(event_text(e))]
    return sum(t not in vocab for t in tokens) / len(tokens) if tokens else 0.0


def features_for(view: IncidentView, out: MethodOutput, method: Method | None = None,
                 needs: tuple[str, ...] = ()) -> dict[str, float]:
    f = extract_features(view.shown, out.evidence, out.raw_score, out.margin)
    if "unseen_token_fraction" in needs:
        if method is None:
            raise ValueError("unseen_token_fraction needs the base method")
        f["unseen_token_fraction"] = unseen_token_fraction(method, view)
    return f


class ReliabilityGate:
    def __init__(self, base: Method, model: ReliabilityModel) -> None:
        self.base, self.model = base, model
        self.name = f"{base.name}+gate"
        self.cites_evidence = base.cites_evidence
        self.last_probability: float | None = None

    def fit(self, train: list[IncidentView], validation: list[IncidentView]) -> dict:
        raise RuntimeError("fit the base method and calibrate the gate with training/calibrate_model.py")

    def predict(self, view: IncidentView) -> MethodOutput:
        out = forced_answer(self.base, view)
        if out.predicted == ABSTAIN:
            self.last_probability = None
            return out
        p = self.model.probability(features_for(view, out, self.base, self.model.needs))
        self.last_probability = p
        if self.model.accept(p):
            return MethodOutput(out.predicted, out.ranked, out.evidence, p, out.predicted, out.raw_score, out.margin)
        return MethodOutput(ABSTAIN, out.ranked, frozenset(), p, out.predicted, out.raw_score, out.margin)
