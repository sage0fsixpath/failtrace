"""FailTrace-RCSI stability metrics (spec section 18).

``RCSI = transformed runs that agree with the original root cause / valid (applicable) transformations``

Labels are compared exactly. An abstention is the label ``"abstain"``, so a diagnosis that turns
into an abstention, or the reverse, is a disagreement. There is no semantic matching between
categories. A high RCSI means the diagnosis is **consistent**, not that it is correct.

The extended metrics are reported separately and never merged into a probability:

* evidence stability: Jaccard similarity of cited evidence after mapping keys back to the original;
* graph stability: F1 of normalised causal edges after mapping keys back;
* remediation stability: share of runs proposing the same remediation template;
* ranking stability: mean overlap of the top-3 ranked categories;
* abstention stability: share of runs making the same abstain/answer decision.

Any root-cause change under a label-preserving transformation marks the diagnosis **unstable**:
these transformations shouldn't change anything.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

ABSTAIN = "abstain"


@dataclass(frozen=True)
class Observation:
    """One pipeline run, with every key already mapped back to the original incident's keys."""

    label: str  # category given, or "abstain"
    ranked: tuple[str, ...]  # candidate categories in rank order
    cited: frozenset[str]  # top hypothesis evidence (original keys)
    edges: frozenset[tuple[str, str, str]]  # normalised causal edges (original keys)
    remediation: str | None  # template key of the first recommended fix
    injected_cited: frozenset[str] = frozenset()  # cited keys that don't exist in the original (injected)


@dataclass(frozen=True)
class Trial:
    transformation: str
    applicable: bool
    note: str
    observation: Observation | None = None
    extra: dict = field(default_factory=dict)


def jaccard(a: frozenset, b: frozenset) -> float:
    return 1.0 if not a and not b else len(a & b) / len(a | b)


def edge_f1(a: frozenset, b: frozenset) -> float:
    if not a and not b:
        return 1.0
    tp = len(a & b)
    p = tp / len(b) if b else 0.0
    r = tp / len(a) if a else 0.0
    return 2 * p * r / (p + r) if p + r else 0.0


def _overlap(a: Sequence[str], b: Sequence[str], k: int = 3) -> float:
    a, b = list(a[:k]), list(b[:k])
    return 1.0 if not a and not b else len(set(a) & set(b)) / max(len(a), len(b))


def summarise(original: Observation, trials: Sequence[Trial]) -> dict:
    valid = [t for t in trials if t.applicable and t.observation is not None]
    if not valid:
        return {"rcsi": None, "valid_trials": 0, "is_unstable": None,
                "note": "no transformation was applicable to this incident"}
    obs = [t.observation for t in valid]
    agree = [o.label == original.label for o in obs]
    per_trial = [{
        "transformation": t.transformation,
        "label": t.observation.label,
        "agrees": t.observation.label == original.label,
        "evidence_jaccard": round(jaccard(original.cited, t.observation.cited), 4),
        "graph_edge_f1": round(edge_f1(original.edges, t.observation.edges), 4),
        "same_remediation": t.observation.remediation == original.remediation,
        "top3_overlap": round(_overlap(original.ranked, t.observation.ranked), 4),
        "same_abstention": (t.observation.label == ABSTAIN) == (original.label == ABSTAIN),
        "cited_injected_events": sorted(t.observation.injected_cited),
        "note": t.note,
    } for t in valid]
    n = len(valid)
    rcsi = sum(agree) / n
    influential = sorted({k for p in per_trial if not p["agrees"] for k in p["cited_injected_events"]})
    warnings = []
    if rcsi < 1.0:
        flips = ", ".join(f"{p['transformation']} -> {p['label']}" for p in per_trial if not p["agrees"])
        warnings.append(f"The root cause changed under label-preserving transformations ({flips}).")
    if influential:
        warnings.append(f"Injected irrelevant events were cited as evidence: {', '.join(influential)}.")
    if rcsi == 1.0 and min(p["evidence_jaccard"] for p in per_trial) < 0.5:
        warnings.append("The root cause held, but the cited evidence changed substantially.")
    return {
        "rcsi": round(rcsi, 4),
        "valid_trials": n,
        "not_applicable": [{"transformation": t.transformation, "note": t.note} for t in trials if not t.applicable],
        "evidence_stability": round(sum(p["evidence_jaccard"] for p in per_trial) / n, 4),
        "graph_stability": round(sum(p["graph_edge_f1"] for p in per_trial) / n, 4),
        "remediation_stability": round(sum(p["same_remediation"] for p in per_trial) / n, 4),
        "ranking_stability": round(sum(p["top3_overlap"] for p in per_trial) / n, 4),
        "abstention_stability": round(sum(p["same_abstention"] for p in per_trial) / n, 4),
        "is_unstable": rcsi < 1.0,
        "most_influential_irrelevant_events": influential,
        "warnings": warnings,
        "trials": per_trial,
    }
