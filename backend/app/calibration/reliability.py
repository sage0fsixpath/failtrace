"""Reliability assessment (spec section 20): estimate P(the proposed diagnosis is correct).

The estimate comes from a small logistic model over *method-agnostic, evidence-structure* features:
the method's own score and margin, and what kind of evidence is actually present. That covers errors
carrying a real exception class versus pure symptoms (5xx lines, gateway timeouts, failed health
checks, restarts), and whether the cited evidence is a cause or only a symptom. These features do not
depend on message vocabulary, so they have a better chance than raw model confidence to transfer to
unfamiliar systems. That transfer is an empirical question, answered in evaluation/results.

Parameters are fitted offline (training/calibrate_model.py) on out-of-fold training predictions;
the decision threshold is chosen on validation by risk control. The probability is calibrated on
FailTrace-Lab data only; it is **not** a guarantee for other environments, and the UI says so.
Pure Python at inference time (no scikit-learn dependency in the API).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.events.untrusted import is_injection_suspected, trusted_text
from app.schemas.events import NormalizedEvent

PARAMS_DIR = Path(__file__).resolve().parent / "params"

FEATURE_NAMES: tuple[str, ...] = (
    "raw_score",
    "margin",
    "log_error_events",
    "log_exception_errors",
    "log_symptom_errors",
    "symptom_fraction",
    "log_warning_exceptions",
    "log_cited",
    "cited_has_exception",
    "cited_only_symptoms",
    "has_critical",
)
# Method-specific features a backend may supply in addition (not computable from evidence alone).
OPTIONAL_FEATURES: tuple[str, ...] = (
    "unseen_token_fraction",  # share of error-evidence tokens outside the method's training vocabulary
    "score_logit",  # log-odds of raw_score, for backends whose score is a probability (FailTrace-SLM)
)
# Optional features derived from the base features, so any caller can supply them.
DERIVED_FEATURES: tuple[str, ...] = ("score_logit",)


def derived_features(features: dict[str, float], names: Iterable[str]) -> dict[str, float]:
    out = {}
    if "score_logit" in names:
        p = min(max(features["raw_score"], 1e-6), 1 - 1e-6)
        out["score_logit"] = math.log(p / (1 - p))
    return out

# Wording of downstream symptoms (applies only to error events WITHOUT an exception class).
_SYMPTOM = re.compile(
    r"(?i)\b5\d\d\b|upstream|gateway|bad gateway|health ?check|readiness|liveness|unavailable|"
    r"restart|exited|terminated|crashed|startup (?:failed|aborted)|failed to boot|initiali[sz]ation"
)
_ERROR_LEVELS = {"ERROR", "CRITICAL"}


def is_symptom(e: NormalizedEvent) -> bool:
    """An error-level event that reports an effect (5xx, gateway/health/restart) rather than a cause."""
    if e.severity not in _ERROR_LEVELS or e.error_class:
        return False
    code_5xx = bool(e.error_code and e.error_code.isdigit() and e.error_code.startswith("5"))
    return code_5xx or bool(_SYMPTOM.search(trusted_text(e)))


def extract_features(
    shown: Sequence[NormalizedEvent],
    cited_ids: Iterable[str],
    raw_score: float | None,
    margin: float | None,
) -> dict[str, float]:
    events = [e for e in shown if not is_injection_suspected(e)]
    errors = [e for e in events if e.severity in _ERROR_LEVELS]
    exception_errors = [e for e in errors if e.error_class]
    symptoms = [e for e in errors if is_symptom(e)]
    warning_exc = [e for e in events if e.severity == "WARNING" and e.error_class]
    by_key = {e.event_key: e for e in events}
    cited = [by_key[k] for k in cited_ids if k in by_key]
    return {
        "raw_score": float(raw_score or 0.0),
        "margin": float(margin or 0.0),
        "log_error_events": math.log1p(len(errors)),
        "log_exception_errors": math.log1p(len(exception_errors)),
        "log_symptom_errors": math.log1p(len(symptoms)),
        "symptom_fraction": len(symptoms) / len(errors) if errors else 0.0,
        "log_warning_exceptions": math.log1p(len(warning_exc)),
        "log_cited": math.log1p(len(cited)),
        "cited_has_exception": float(any(e.error_class for e in cited)),
        "cited_only_symptoms": float(bool(cited) and all(is_symptom(e) for e in cited)),
        "has_critical": float(any(e.severity == "CRITICAL" for e in events)),
    }


@dataclass(frozen=True)
class ReliabilityModel:
    method: str
    feature_names: tuple[str, ...]
    mean: tuple[float, ...]
    scale: tuple[float, ...]
    coef: tuple[float, ...]
    intercept: float
    threshold: float
    target_risk: float
    calibrated_on: str  # dataset fingerprint + split description
    # Per-risk-target thresholds measured on the calibration data:
    # ({"risk_target", "threshold", "coverage", "selective_risk"}, ...). Empty for older parameter files.
    operating_points: tuple[dict, ...] = ()

    def threshold_for(self, risk_target: float | None) -> float:
        """Threshold for a workspace's risk target. Exact preset if calibrated; otherwise the nearest
        *stricter* calibrated target; otherwise the default threshold. Never more permissive than asked."""
        if risk_target is None or not self.operating_points:
            return self.threshold
        points = sorted(self.operating_points, key=lambda p: p["risk_target"])
        exact = [p for p in points if abs(p["risk_target"] - risk_target) < 1e-9]
        if exact:
            return float(exact[0]["threshold"])
        stricter = [p for p in points if p["risk_target"] <= risk_target]
        return float(stricter[-1]["threshold"]) if stricter else max(float(points[0]["threshold"]), self.threshold)

    def probability(self, features: dict[str, float]) -> float:
        z = self.intercept
        for name, mu, sd, w in zip(self.feature_names, self.mean, self.scale, self.coef, strict=True):
            z += w * (features[name] - mu) / (sd or 1.0)
        return 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, z))))

    def accept(self, probability: float) -> bool:
        return probability >= self.threshold

    def to_json(self) -> str:
        return json.dumps(self.__dict__, indent=2)

    @property
    def needs(self) -> tuple[str, ...]:
        """Optional (method-supplied) features this model requires."""
        return tuple(n for n in self.feature_names if n in OPTIONAL_FEATURES)

    @classmethod
    def from_json(cls, text: str) -> ReliabilityModel:
        d = json.loads(text)
        names = tuple(d["feature_names"])
        if not names or not set(names) <= set(FEATURE_NAMES) | set(OPTIONAL_FEATURES):
            raise ValueError("reliability parameters use unknown features")
        tuples = {k: tuple(d[k]) for k in ("feature_names", "mean", "scale", "coef", "operating_points") if k in d}
        return cls(**{**d, **tuples})


RISK_TARGETS: tuple[float, ...] = (0.05, 0.10, 0.20, 0.30)  # presets a workspace may choose
DEFAULT_RISK_TARGET = 0.10
RISK_TARGET_SETTING = "reliability_risk_target"


def is_allowed_risk_target(value: float) -> bool:
    return any(abs(value - t) < 1e-9 for t in RISK_TARGETS)


def workspace_risk_target(settings: dict | None) -> float:
    """The workspace's chosen preset; the default when unset or not an allowed preset."""
    value = (settings or {}).get(RISK_TARGET_SETTING)
    if isinstance(value, int | float) and not isinstance(value, bool) and is_allowed_risk_target(float(value)):
        return float(value)
    return DEFAULT_RISK_TARGET


def gate_features(diagnosis, shown: Sequence[NormalizedEvent], needs: Iterable[str] = ()) -> dict[str, float]:
    """Features of a verified, non-abstaining diagnosis, as the gate sees them (plus requested derived ones)."""
    hyps = diagnosis.root_cause_hypotheses
    margin = hyps[0].score - (hyps[1].score if len(hyps) > 1 else 0.0)
    features = extract_features(shown, hyps[0].supporting_evidence_ids, hyps[0].score, margin)
    features.update(derived_features(features, needs))
    return features


def assess_and_gate(diagnosis, shown: Sequence[NormalizedEvent], model: ReliabilityModel,
                    risk_target: float | None = None):
    """Apply the gate to a verified diagnosis. Returns (diagnosis, assessment or None).

    ``risk_target`` is the workspace's accepted share of wrong answers among answered incidents
    (default: the model's calibrated default). Only a diagnosis that was going to be given is
    assessed. Below the threshold the diagnosis is withheld: it becomes an abstention, remediation is
    removed, and the ranked candidates stay visible so a human can investigate.
    """
    from app.schemas.diagnosis import ReliabilityAssessment

    if diagnosis.abstain or not diagnosis.root_cause_hypotheses:
        return diagnosis, None
    features = gate_features(diagnosis, shown, model.needs)
    p = model.probability(features)
    threshold = model.threshold_for(risk_target)
    accepted = p >= threshold
    assessment = ReliabilityAssessment(probability=round(p, 4), threshold=threshold, accepted=accepted,
                                       risk_target=risk_target if risk_target is not None else model.target_risk,
                                       model=f"reliability-{model.method}", calibrated_on=model.calibrated_on,
                                       features={k: round(v, 4) for k, v in features.items()})
    if accepted:
        return diagnosis, assessment
    out = diagnosis.model_copy(deep=True)
    out.abstain = True
    out.uncertainty_level = "high"
    out.recommended_fixes = []
    out.failure_chain = []  # a causal story built on a withheld hypothesis must not be presented
    out.verification_steps = []
    out.limitations = [*out.limitations,
                       f"Reliability gate withheld the diagnosis: estimated reliability {p:.2f} is below the "
                       f"threshold {threshold:.2f} (risk target {assessment.risk_target:.0%}). "
                       f"Candidates are listed for human investigation."]
    return out, assessment


def load_model(method: str) -> ReliabilityModel | None:
    path = PARAMS_DIR / f"reliability-{method}.json"
    return ReliabilityModel.from_json(path.read_text(encoding="utf-8")) if path.exists() else None
