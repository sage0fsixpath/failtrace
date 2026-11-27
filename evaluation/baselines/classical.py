"""Classical learned baselines (FailTrace-Bench baselines 2 and 3).

* ``TfidfLogReg``: TF-IDF over the shown evidence + multinomial logistic regression. Evidence is
  attributed by scoring each shown event's features against the predicted class's coefficients.
* ``SvdBoosting``: TF-IDF -> TruncatedSVD -> HistGradientBoosting. Cannot cite evidence.

Protocol (ADR-0005): fit on ``train`` only; choose hyperparameters and the abstention threshold on
``validation`` only; the caller scores ``test`` / ``test_ood`` once with the frozen model.

Features use only what the product shows a model: severity, error class/code and the message of each
selected event. Service names are excluded (they vary per run). Numbers, hex identifiers and hostnames
under the lab's reserved ``.invalid`` TLD are masked, so a lab safety choice cannot act as a shortcut.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score

from app.events.untrusted import trusted_text
from app.schemas.events import NormalizedEvent
from baselines.pipeline import ABSTAIN, IncidentView, MethodOutput

SEED = 1234
# With no evidence at all a learned model must not answer from its intercept.
NO_EVIDENCE = MethodOutput(ABSTAIN, (), frozenset(), None, None)
THRESHOLDS = [round(x, 2) for x in np.arange(0.0, 0.95, 0.05)]
_MASKS = [
    (re.compile(r"\b[\w.-]+\.invalid\b"), " HOSTNAME "),
    (re.compile(r"\b[0-9a-f]{8,}\b"), " HEXID "),
    (re.compile(r"\d+"), " NUM "),
]


def event_text(e: NormalizedEvent) -> str:
    # Same view as the product: user-controlled spans are masked before any model sees the text.
    text = " ".join(p for p in (e.severity, e.error_class, e.error_code, trusted_text(e)) if p)
    for rx, token in _MASKS:
        text = rx.sub(token, text)
    return text


def incident_text(view: IncidentView) -> str:
    return "\n".join(event_text(e) for e in view.shown)


def _vectorizer() -> TfidfVectorizer:
    # Tokens keep dots so exception classes stay whole (sqlalchemy.exc.TimeoutError).
    return TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True,
                           token_pattern=r"(?u)\b[\w.]+\b")  # noqa: S106 - regex, not a password


def _choose_threshold(probs: np.ndarray, classes: Sequence[str], views: Sequence[IncidentView]) -> float:
    """Abstain when the top probability is below tau; tau maximises validation accuracy (all subsets
    whose gold label is a single class: standard + incomplete)."""
    scored = [(i, v) for i, v in enumerate(views) if v.record.subset in ("standard", "incomplete")]
    best_tau, best_acc = 0.0, -1.0
    for tau in THRESHOLDS:
        correct = 0
        for i, v in scored:
            j = int(np.argmax(probs[i]))
            pred = classes[j] if probs[i, j] >= tau else ABSTAIN
            correct += pred == v.gold
        acc = correct / len(scored)
        if acc > best_acc + 1e-12:  # ties keep the smaller threshold
            best_tau, best_acc = tau, acc
    return best_tau


def _output(prob_row: np.ndarray, classes: Sequence[str], tau: float, evidence: frozenset[str]) -> MethodOutput:
    order = np.argsort(-prob_row)
    ranked = tuple(classes[j] for j in order if classes[j] != ABSTAIN)
    j = int(order[0])
    top, conf = classes[j], float(prob_row[j])
    predicted = top if conf >= tau else ABSTAIN
    runner_up = float(prob_row[order[1]]) if len(order) > 1 else 0.0
    return MethodOutput(predicted, ranked, evidence if predicted != ABSTAIN else frozenset(), conf, top,
                        raw_score=conf, margin=conf - runner_up)


class TfidfLogReg:
    name = "tfidf-logreg"
    cites_evidence = True
    C_GRID = (0.3, 1.0, 3.0, 10.0, 30.0)
    EVIDENCE_TOP_K = 3

    def fit(self, train: list[IncidentView], validation: list[IncidentView]) -> dict:
        x_train_text = [incident_text(v) for v in train]
        y_train = [v.training_label for v in train]
        val_std = [v for v in validation if v.record.subset == "standard"]
        best = None
        for c in self.C_GRID:
            vec = _vectorizer()
            x = vec.fit_transform(x_train_text)
            clf = LogisticRegression(C=c, max_iter=5000, class_weight="balanced", random_state=SEED)
            clf.fit(x, y_train)
            pred = clf.predict(vec.transform([incident_text(v) for v in val_std]))
            score = f1_score([v.gold for v in val_std], pred, average="macro")
            if best is None or score > best[0]:
                best = (score, c, vec, clf)
        assert best is not None
        _, self.C, self.vec, self.clf = best
        self.classes = list(self.clf.classes_)
        val_probs = self.clf.predict_proba(self.vec.transform([incident_text(v) for v in validation]))
        self.tau = _choose_threshold(val_probs, self.classes, validation)
        return {"C": self.C, "abstain_threshold": self.tau, "validation_macro_f1_at_C": round(best[0], 4),
                "vocabulary": len(self.vec.vocabulary_), "classes": self.classes}

    def _evidence(self, view: IncidentView, cls: str) -> frozenset[str]:
        if cls == ABSTAIN or not view.shown:
            return frozenset()
        k = self.classes.index(cls)
        coef = self.clf.coef_[k] if self.clf.coef_.shape[0] > 1 else self.clf.coef_[0]
        x = self.vec.transform([event_text(e) for e in view.shown])
        scores = x @ coef
        ranked = sorted(zip(scores, (e.event_key for e in view.shown), strict=True), reverse=True)
        return frozenset(key for s, key in ranked[: self.EVIDENCE_TOP_K] if s > 0)

    def predict(self, view: IncidentView) -> MethodOutput:
        if not view.shown:
            return NO_EVIDENCE
        probs = self.clf.predict_proba(self.vec.transform([incident_text(view)]))[0]
        top = self.classes[int(np.argmax(probs))]
        return _output(probs, self.classes, self.tau, self._evidence(view, top))


class SvdBoosting:
    name = "svd-hgboost"
    cites_evidence = False
    GRID = ((64, 0.05), (64, 0.1), (128, 0.05), (128, 0.1))

    def fit(self, train: list[IncidentView], validation: list[IncidentView]) -> dict:
        x_train_text = [incident_text(v) for v in train]
        y_train = [v.training_label for v in train]
        val_std = [v for v in validation if v.record.subset == "standard"]
        self.vec = _vectorizer()
        x_train = self.vec.fit_transform(x_train_text)
        best = None
        for n_comp, lr in self.GRID:
            svd = TruncatedSVD(n_components=min(n_comp, x_train.shape[1] - 1), random_state=SEED)
            z = svd.fit_transform(x_train)
            clf = HistGradientBoostingClassifier(learning_rate=lr, max_iter=300, random_state=SEED,
                                                 class_weight="balanced", early_stopping=False)
            clf.fit(z, y_train)
            pred = clf.predict(svd.transform(self.vec.transform([incident_text(v) for v in val_std])))
            score = f1_score([v.gold for v in val_std], pred, average="macro")
            if best is None or score > best[0]:
                best = (score, n_comp, lr, svd, clf)
        assert best is not None
        _, self.n_comp, self.lr, self.svd, self.clf = best
        self.classes = list(self.clf.classes_)
        val_probs = self.clf.predict_proba(self.svd.transform(self.vec.transform(
            [incident_text(v) for v in validation])))
        self.tau = _choose_threshold(val_probs, self.classes, validation)
        return {"svd_components": self.n_comp, "learning_rate": self.lr, "abstain_threshold": self.tau,
                "validation_macro_f1": round(best[0], 4), "classes": self.classes}

    def predict(self, view: IncidentView) -> MethodOutput:
        if not view.shown:
            return NO_EVIDENCE
        probs = self.clf.predict_proba(self.svd.transform(self.vec.transform([incident_text(view)])))[0]
        return _output(probs, self.classes, self.tau, frozenset())
