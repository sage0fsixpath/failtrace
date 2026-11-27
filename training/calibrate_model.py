"""Fit the reliability gate for each evaluated method (spec section 20).

    backend\\.venv\\Scripts\\python training\\calibrate_model.py

Protocol (ADR-0005):
1. Base method hyperparameters are chosen exactly as in evaluation (fit on train, grid on validation).
2. **Out-of-fold** base predictions on train: 5 folds grouped by family, so no incident is scored by
   a model that saw it or its near-duplicates. The rule method needs no folds (it is not trained).
3. A logistic reliability model is fitted on those OOF predictions. Its target is "the forced answer is
   correct"; for healthy and incomplete-evidence incidents any answer is wrong.
4. The threshold is chosen on **validation** by risk control: the lowest threshold (highest coverage)
   whose selective risk over all validation incidents is <= TARGET_RISK. Validation is
   in-distribution, so this guarantees nothing under shift; test_ood measures what transfers.
5. Parameters are written to backend/app/calibration/params/ and a report to evaluation/results/.
Test splits are never read here.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import numpy as np  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.model_selection import GroupKFold  # noqa: E402

from app.calibration.reliability import FEATURE_NAMES, PARAMS_DIR, ReliabilityModel  # noqa: E402
from baselines.classical import SvdBoosting, TfidfLogReg  # noqa: E402
from baselines.pipeline import ABSTAIN, IncidentView, build_view  # noqa: E402
from baselines.reliability_gate import features_for, forced_answer  # noqa: E402
from baselines.rule_based import RuleBasedMethod  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"
TARGET_RISK = 0.10
FOLDS = 5
SEED = 1234


def is_correct(view: IncidentView, predicted: str) -> bool:
    rec = view.record
    if rec.subset == "multi_fault":
        return predicted in {rec.root_cause_category, *(a.category for a in rec.additional_root_causes)}
    return predicted == view.gold  # healthy / incomplete: gold is "abstain", so any answer is wrong


def rows_for(method, views: list[IncidentView]) -> tuple[np.ndarray, np.ndarray, int]:
    """Feature matrix and correctness for incidents the method answered; plus count it abstained on."""
    x, y, abstained = [], [], 0
    for v in views:
        out = forced_answer(method, v)
        if out.predicted == ABSTAIN:
            abstained += 1
            continue
        f = features_for(v, out)
        x.append([f[n] for n in FEATURE_NAMES])
        y.append(is_correct(v, out.predicted))
    return np.asarray(x, dtype=float), np.asarray(y, dtype=int), abstained


def make_method(key: str, fixed: dict | None = None):
    if key == "rule_based":
        return RuleBasedMethod()
    if key == "tfidf_lr":
        m = TfidfLogReg()
        if fixed:
            m.C_GRID = (fixed["C"],)
        return m
    m = SvdBoosting()
    if fixed:
        m.GRID = ((fixed["svd_components"], fixed["learning_rate"]),)
    return m


def oof_rows(key: str, fixed: dict, train: list[IncidentView], validation: list[IncidentView]):
    if key == "rule_based":
        return rows_for(make_method(key), train)
    groups = [v.record.family_id for v in train]
    xs, ys, abst = [], [], 0
    for fold, (tr, te) in enumerate(GroupKFold(n_splits=FOLDS).split(train, groups=groups)):
        m = make_method(key, fixed)
        m.fit([train[i] for i in tr], validation)
        x, y, a = rows_for(m, [train[i] for i in te])
        xs.append(x)
        ys.append(y)
        abst += a
        print(f"    fold {fold + 1}/{FOLDS}: {len(te)} incidents, OOF accuracy of answers {y.mean():.3f}")
    return np.vstack(xs), np.concatenate(ys), abst


def choose_threshold(p: np.ndarray, correct: np.ndarray, n_total: int,
                     target: float = TARGET_RISK) -> tuple[float, dict]:
    """Highest coverage with selective risk <= target (coverage measured over all incidents)."""
    best = None
    for t in sorted(set(np.round(p, 4)).union({1.01})):
        accepted = p >= t
        n_acc = int(accepted.sum())
        risk = float(1 - correct[accepted].mean()) if n_acc else 0.0
        if risk <= target:
            best = (float(t), {"coverage": n_acc / n_total, "selective_risk": risk, "answered": n_acc})
            break
    assert best is not None  # t = 1.01 (answer nothing) always satisfies the constraint
    return best


def ece(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    total = 0.0
    for b in range(bins):
        m = (p > b / bins) & (p <= (b + 1) / bins) if b else (p <= 1 / bins)
        if m.any():
            total += m.mean() * abs(y[m].mean() - p[m].mean())
    return float(total)


def main() -> int:
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fingerprint = dataset_fingerprint(records)
    train = [build_view(r) for r in records if r.split == "train"]
    validation = [build_view(r) for r in records if r.split == "validation"]
    print(f"train {len(train)}, validation {len(validation)} incidents (test splits are not read)")
    PARAMS_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "dataset": {"file": DATASET.name, "fingerprint": fingerprint},
        "target_risk": TARGET_RISK,
        "run_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "methods": {},
    }

    for key in ("rule_based", "tfidf_lr", "svd_hgb"):
        base = make_method(key)
        fixed = base.fit(train, validation)  # same hyperparameter selection as evaluation
        print(f"== {base.name}: base fit {json.dumps({k: v for k, v in fixed.items() if k != 'classes'})}")
        x_oof, y_oof, abst = oof_rows(key, fixed, train, validation)
        mean, scale = x_oof.mean(axis=0), x_oof.std(axis=0)
        scale[scale == 0] = 1.0
        clf = LogisticRegression(C=1.0, max_iter=5000, random_state=SEED)
        clf.fit((x_oof - mean) / scale, y_oof)

        x_val, y_val, val_abst = rows_for(base, validation)
        p_val = clf.predict_proba((x_val - mean) / scale)[:, 1]
        threshold, at = choose_threshold(p_val, y_val, len(validation))
        model = ReliabilityModel(
            method=base.name,
            feature_names=FEATURE_NAMES,
            mean=tuple(map(float, mean)),
            scale=tuple(map(float, scale)),
            coef=tuple(map(float, clf.coef_[0])),
            intercept=float(clf.intercept_[0]),
            threshold=threshold,
            target_risk=TARGET_RISK,
            calibrated_on=(
                f"failtrace-lab {fingerprint}: OOF train ({FOLDS}-fold, family-grouped) + validation threshold"
            ),
        )
        (PARAMS_DIR / f"reliability-{base.name}.json").write_text(model.to_json(), encoding="utf-8")
        report["methods"][base.name] = {
            "base_fit": {k: v for k, v in fixed.items() if k != "classes"},
            "oof_rows": int(len(y_oof)),
            "oof_base_answer_accuracy": float(y_oof.mean()),
            "oof_base_abstained": abst,
            "validation": {
                "answered_by_base": int(len(y_val)),
                "base_abstained": val_abst,
                "base_answer_accuracy": float(y_val.mean()),
                "brier": float(np.mean((p_val - y_val) ** 2)),
                "ece": ece(p_val, y_val),
                "threshold": threshold,
                **at,
            },
            "coefficients": dict(zip(FEATURE_NAMES, map(float, clf.coef_[0]), strict=True)),
        }
        v = report["methods"][base.name]["validation"]
        print(
            f"   gate: threshold {threshold:.3f} -> validation coverage {v['coverage']:.3f}, "
            f"selective risk {v['selective_risk']:.3f}; Brier {v['brier']:.3f}, ECE {v['ece']:.3f}"
        )

    out = ROOT / "evaluation" / "results" / f"calibration_{fingerprint}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)} and {PARAMS_DIR.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
