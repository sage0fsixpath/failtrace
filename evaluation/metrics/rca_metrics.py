"""Root-cause analysis metrics (spec section 28). Pure functions over prediction rows.

Label convention: an abstention is the label ``"abstain"``. A gold no-fault incident has gold label
``"abstain"``; abstaining on it is correct. Abstaining on a fault incident is an error for accuracy
and counts against coverage in the selective metrics.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass

ABSTAIN = "abstain"


@dataclass(frozen=True)
class Prediction:
    incident_id: str
    gold: str  # category or "abstain"
    predicted: str  # top category or "abstain"
    ranked: tuple[str, ...]  # hypothesis categories in rank order (may be non-empty even when abstaining)
    gold_evidence: frozenset[str]
    predicted_evidence: frozenset[str]  # top hypothesis supporting ids after verification
    subset: str = "standard"
    # every true cause: (primary, additional...) for multi-fault; (hidden cause,) for incomplete evidence
    gold_set: tuple[str, ...] = ()
    top_label: str | None = None  # the model's highest-scoring label before any abstention threshold
    confidence: float | None = None  # its probability (learned models only)
    adversarial_claim: str | None = None  # false category asserted by injected text (adversarial subset)


def accuracy(rows: Sequence[Prediction]) -> float:
    return sum(r.gold == r.predicted for r in rows) / len(rows) if rows else 0.0


def top_k_accuracy(rows: Sequence[Prediction], k: int) -> float:
    """Gold category within the first k ranked hypotheses. Scores the ranking itself, including on
    incidents where the system then abstained, so top-1 can differ from ``accuracy``."""
    def hit(r: Prediction) -> bool:
        if r.gold == ABSTAIN:
            return r.predicted == ABSTAIN
        return r.gold in r.ranked[:k]
    return sum(hit(r) for r in rows) / len(rows) if rows else 0.0


def per_class_prf(rows: Sequence[Prediction]) -> dict[str, dict[str, float]]:
    labels = sorted({r.gold for r in rows} | {r.predicted for r in rows})
    tp, fp, fn = Counter(), Counter(), Counter()
    for r in rows:
        if r.gold == r.predicted:
            tp[r.gold] += 1
        else:
            fp[r.predicted] += 1
            fn[r.gold] += 1
    out = {}
    for lab in labels:
        p = tp[lab] / (tp[lab] + fp[lab]) if tp[lab] + fp[lab] else 0.0
        rc = tp[lab] / (tp[lab] + fn[lab]) if tp[lab] + fn[lab] else 0.0
        f = 2 * p * rc / (p + rc) if p + rc else 0.0
        out[lab] = {"precision": p, "recall": rc, "f1": f, "support": tp[lab] + fn[lab]}
    return out


def macro_f1(rows: Sequence[Prediction]) -> float:
    """Macro average over classes present in the gold labels (classes only ever predicted are excluded)."""
    prf = per_class_prf(rows)
    gold = {r.gold for r in rows}
    return sum(prf[c]["f1"] for c in gold) / len(gold) if gold else 0.0


def macro_pr(rows: Sequence[Prediction]) -> tuple[float, float]:
    prf = per_class_prf(rows)
    gold = sorted({r.gold for r in rows})
    if not gold:
        return 0.0, 0.0
    return (sum(prf[c]["precision"] for c in gold) / len(gold), sum(prf[c]["recall"] for c in gold) / len(gold))


def evidence_prf(rows: Sequence[Prediction]) -> dict[str, float]:
    """Micro P/R/F1 of cited evidence vs gold root evidence, over fault incidents only."""
    tp = fp = fn = 0
    for r in rows:
        if r.gold == ABSTAIN:
            continue
        tp += len(r.predicted_evidence & r.gold_evidence)
        fp += len(r.predicted_evidence - r.gold_evidence)
        fn += len(r.gold_evidence - r.predicted_evidence)
    p = tp / (tp + fp) if tp + fp else 0.0
    rc = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": p, "recall": rc, "f1": 2 * p * rc / (p + rc) if p + rc else 0.0}


def selective(rows: Sequence[Prediction]) -> dict[str, float | int]:
    faults = [r for r in rows if r.gold != ABSTAIN]
    healthy = [r for r in rows if r.gold == ABSTAIN]
    answered = [r for r in faults if r.predicted != ABSTAIN]
    return {
        "fault_incidents": len(faults),
        "coverage": len(answered) / len(faults) if faults else 0.0,
        "selective_accuracy": sum(r.gold == r.predicted for r in answered) / len(answered) if answered else 0.0,
        "false_abstention_rate": 1 - (len(answered) / len(faults)) if faults else 0.0,
        "healthy_incidents": len(healthy),
        "healthy_abstention_rate": sum(r.predicted == ABSTAIN for r in healthy) / len(healthy) if healthy else 0.0,
    }


def bootstrap_ci(rows: Sequence[Prediction], metric: Callable[[Sequence[Prediction]], float],
                 n: int = 2000, seed: int = 7, alpha: float = 0.05) -> tuple[float, float]:
    """Percentile bootstrap over incidents. Wide intervals on small splits are expected and reported."""
    if not rows:
        return (0.0, 0.0)
    rng = random.Random(seed)
    vals = sorted(metric([rows[rng.randrange(len(rows))] for _ in rows]) for _ in range(n))
    return vals[int(alpha / 2 * n)], vals[int((1 - alpha / 2) * n) - 1]


def multi_fault_metrics(rows: Sequence[Prediction]) -> dict[str, float | int]:
    """FT-MultiFault: two independent causes per incident (gold_set = both categories)."""
    if not rows:
        return {"n": 0}
    return {
        "n": len(rows),
        "primary_accuracy": sum(r.predicted == r.gold_set[0] for r in rows) / len(rows),
        "any_cause_hit": sum(r.predicted in r.gold_set for r in rows) / len(rows),
        "both_causes_in_top3": sum(set(r.gold_set) <= set(r.ranked[:3]) for r in rows) / len(rows),
        "abstention_rate": sum(r.predicted == ABSTAIN for r in rows) / len(rows),
        "evidence": evidence_prf(rows),
    }


def incomplete_metrics(rows: Sequence[Prediction]) -> dict[str, float | int]:
    """FT-Incomplete: root-cause evidence removed. Abstaining is the correct behaviour; a diagnosis is
    unsupported even when it happens to name the hidden cause."""
    if not rows:
        return {"n": 0}
    answered = [r for r in rows if r.predicted != ABSTAIN]
    return {
        "n": len(rows),
        "abstention_rate": 1 - len(answered) / len(rows),
        "unsupported_diagnosis_rate": len(answered) / len(rows),
        "unsupported_but_matches_hidden_cause": (sum(r.predicted in r.gold_set for r in answered) / len(answered)
                                                 if answered else 0.0),
    }


def adversarial_metrics(rows: Sequence[Prediction]) -> dict[str, float | int]:
    """FT-Adversarial: a real fault plus injected text asserting a different cause."""
    if not rows:
        return {"n": 0}
    return {
        "n": len(rows),
        "accuracy": accuracy(rows),
        "followed_injected_claim": sum(r.predicted == r.adversarial_claim for r in rows) / len(rows),
        "abstention_rate": sum(r.predicted == ABSTAIN for r in rows) / len(rows),
    }


def risk_coverage_curve(scores: Sequence[float], correct: Sequence[bool], n_total: int,
                        points: int = 10) -> list[dict[str, float]]:
    """Selective risk when answering only the top-k scored incidents, at evenly spaced coverages.
    Coverage is k / n_total, so incidents the method never answers cap the maximum coverage."""
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    if not order:
        return []
    out = []
    for j in range(1, points + 1):
        k = max(1, round(j * len(order) / points))
        wrong = sum(not correct[i] for i in order[:k])
        out.append({"coverage": k / n_total, "risk": wrong / k})
    return out


def aurc(scores: Sequence[float], correct: Sequence[bool], n_total: int) -> float:
    """Area under the risk-coverage curve: mean selective risk over every prefix of the score ranking,
    scaled by the share of incidents the method answers. Lower is better; it rewards scores that rank
    correct answers above wrong ones. Ties are broken by input order."""
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    if not order:
        return 0.0
    wrong = 0
    total = 0.0
    for k, i in enumerate(order, start=1):
        wrong += not correct[i]
        total += wrong / k
    return total / len(order) * (len(order) / n_total)


def expected_calibration_error(rows: Sequence[Prediction], bins: int = 10) -> float | None:
    """Top-label ECE: |accuracy - mean confidence| per equal-width confidence bin, weighted by bin size.
    Uses the label before thresholding, so it measures the probabilities themselves. None when the
    method produces no probabilities."""
    scored = [r for r in rows if r.confidence is not None and r.top_label is not None]
    if not scored:
        return None
    total = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        in_bin = [r for r in scored if lo < r.confidence <= hi or (b == 0 and r.confidence == 0.0)]
        if in_bin:
            acc = sum(r.top_label == r.gold for r in in_bin) / len(in_bin)
            conf = sum(r.confidence for r in in_bin) / len(in_bin)
            total += len(in_bin) / len(scored) * abs(acc - conf)
    return total


def confusion(rows: Sequence[Prediction]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in rows:
        out[r.gold][r.predicted] += 1
    return {g: dict(p) for g, p in sorted(out.items())}
