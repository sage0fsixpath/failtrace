"""The product's rule-based diagnoser (with verification), wrapped as an evaluated method. Not trained."""

from __future__ import annotations

from app.evidence.verifier import verify_diagnosis
from app.inference.base import DiagnosisRequest
from app.inference.rule_based import RuleBasedDiagnoser
from baselines.pipeline import ABSTAIN, IncidentView, MethodOutput


class RuleBasedMethod:
    name = "rule-based-baseline"
    cites_evidence = True

    def __init__(self) -> None:
        self.model = RuleBasedDiagnoser()

    def fit(self, train: list[IncidentView], validation: list[IncidentView]) -> dict:
        return {"trained": False, "version": self.model.version}

    def predict(self, view: IncidentView) -> MethodOutput:
        # Neutral title: the scenario name is a label and must never reach the model.
        raw = self.model.diagnose(DiagnosisRequest("Incident", view.shown))
        out, _ = verify_diagnosis(raw, view.shown, view.line_counts)
        hyps = out.root_cause_hypotheses
        ranked = tuple(h.category.value for h in hyps)
        top_evidence = frozenset(hyps[0].supporting_evidence_ids) if ranked and not out.abstain else frozenset()
        score = hyps[0].score if hyps else None
        margin = (hyps[0].score - (hyps[1].score if len(hyps) > 1 else 0.0)) if hyps else None
        return MethodOutput(ABSTAIN if out.abstain or not ranked else ranked[0], ranked, top_evidence,
                            raw_score=score, margin=margin)
