"""Calibrate reliability gates on the calibration-only system (dataset v0.6+).

    backend\\.venv\\Scripts\\python training\\calibrate_on_system.py            # select + save gates
    backend\\.venv\\Scripts\\python training\\calibrate_on_system.py --points   # only add operating points

Why: train-internal shift simulations could not reproduce the held-out system's compound shift
(new wording in every list, unseen exception types, a new format and services). v0.6 adds
``catalog-svc``: a fourth system with its *own* vocabulary and calibration-only exception variants,
placed in the ``calibration`` split. It is never trained on and never tested on.

Protocol:
1. Base methods are fitted exactly as in evaluation (train, with grid and threshold on validation).
2. Forced answers are collected on the calibration split. Their correctness is the gate target, using
   the same rule as evaluation.
3. Candidates are compared with **cross-fitted** AURC on the calibration split (family-grouped
   folds, so no incident is scored by a gate fitted on it or its near-duplicates):
   - A: the in-distribution gate (training/calibrate_model.py; ``.indist.json`` once replaced);
   - B: base features;
   - C: B plus unseen-token fraction (learned methods only);
   - D: score and margin only.
4. Threshold: highest coverage with cross-fitted selective risk <= TARGET_RISK, or the pre-declared
   utility fallback when that coverage is under MIN_COVERAGE.
5. Operating points: for each workspace preset in RISK_TARGETS, the highest-coverage threshold whose
   cross-fitted risk is within that target, with the coverage and risk it gave. The default preset
   (TARGET_RISK) reuses the step-4 threshold, so the product default is unchanged.
6. The winning gate is refitted on the whole calibration split and saved. If A wins, nothing changes.
   Test splits are never read.

``--points`` recomputes step 5 for the gates already saved (same features, same folds) and adds the
operating points without changing any coefficient or the default threshold. It refuses to write if
the recomputed default threshold differs from the saved one.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation", ROOT / "training"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import numpy as np  # noqa: E402
from calibrate_model import TARGET_RISK, choose_threshold, ece, is_correct, make_method  # noqa: E402
from calibrate_shift_aware import CANDIDATES, MIN_COVERAGE, WRONG_COST, _fit  # noqa: E402
from sklearn.model_selection import GroupKFold  # noqa: E402

from app.calibration.reliability import (  # noqa: E402
    FEATURE_NAMES,
    PARAMS_DIR,
    RISK_TARGETS,
    ReliabilityModel,
    load_model,
)
from baselines.pipeline import ABSTAIN, build_view  # noqa: E402
from baselines.reliability_gate import features_for, forced_answer  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402
from metrics.rca_metrics import aurc  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"
FOLDS = 5
METHOD_KEYS = ("rule_based", "tfidf_lr", "svd_hgb")


def threshold_for(p: np.ndarray, y: np.ndarray, n_total: int) -> tuple[float, dict, str]:
    threshold, at = choose_threshold(p, y, n_total)
    if at["coverage"] >= MIN_COVERAGE:
        return threshold, at, f"risk<={TARGET_RISK}"
    best = max(sorted(set(np.round(p, 4))), key=lambda t: (y[p >= t].sum() - WRONG_COST * (1 - y[p >= t]).sum(), -t))
    acc = p >= best
    return float(best), {"coverage": int(acc.sum()) / n_total, "selective_risk": float(1 - y[acc].mean()),
                         "answered": int(acc.sum())}, f"max(correct - {WRONG_COST}*wrong) (risk target infeasible)"


def operating_points(p: np.ndarray, y: np.ndarray, n_total: int, default_threshold: float,
                     default_at: dict) -> list[dict]:
    """One point per workspace preset, measured on cross-fitted calibration probabilities."""
    points = []
    for target in RISK_TARGETS:
        if abs(target - TARGET_RISK) < 1e-9:
            t, at = default_threshold, default_at
        else:
            t, at = choose_threshold(p, y, n_total, target=target)
        points.append({"risk_target": target, "threshold": round(float(t), 4),
                       "coverage": round(float(at["coverage"]), 4),
                       "selective_risk": round(float(at["selective_risk"]), 4),
                       "feasible": bool(at["coverage"] >= MIN_COVERAGE)})
    # choose_threshold returns the lowest threshold meeting the target, so a looser target never gets a
    # higher threshold than a stricter one. Check it rather than assume it.
    assert all(a["threshold"] >= b["threshold"] for a, b in zip(points, points[1:], strict=False)), points
    return points


def collect_rows(key: str, train, validation, calibration):
    base = make_method(key)
    fit = base.fit(train, validation)
    rows = []
    for v in calibration:
        out = forced_answer(base, v)
        if out.predicted == ABSTAIN:
            continue
        feats = features_for(v, out, base, ("unseen_token_fraction",) if key != "rule_based" else ())
        rows.append({"family": v.record.family_id, "correct": is_correct(v, out.predicted), "features": feats})
    y = np.array([r["correct"] for r in rows], dtype=int)
    return base, fit, rows, y, [r["family"] for r in rows]


def cross_fit(rows: list[dict], y: np.ndarray, groups: list[str], names) -> np.ndarray:
    x = np.array([[r["features"][n] for n in names] for r in rows])
    p = np.zeros(len(rows))
    for tr, te in GroupKFold(n_splits=FOLDS).split(x, y, groups=groups):
        mean, scale, clf = _fit(x[tr], y[tr])
        p[te] = clf.predict_proba((x[te] - mean) / scale)[:, 1]
    return p


def save_pass_through(base, fit, rows, y, n_total, path, backup, fingerprint) -> dict:
    """No wrong answers (or no right ones) on the calibration system: nothing to separate.

    With only one class a gate can't be fitted. If every answer was right, the honest gate accepts
    every answer. Its probability is the smoothed observed accuracy (k + 0.5) / (n + 1), and it
    records the rule-of-three 95% upper bound on risk (3 / n). If every answer was wrong, it
    withholds everything.
    """
    n, k = len(y), int(y.sum())
    p = (k + 0.5) / (n + 1)
    all_right = k == n
    threshold = 0.0 if all_right else 1.0
    upper = round(3 / n, 4) if all_right and n else None
    points = tuple({"risk_target": t, "threshold": threshold,
                    "coverage": round(n / n_total, 4) if all_right else 0.0,
                    "selective_risk": 0.0 if all_right else 1.0, "feasible": all_right}
                   for t in RISK_TARGETS)
    names = ("raw_score",)
    model = ReliabilityModel(
        method=base.name, feature_names=names, mean=(0.0,), scale=(1.0,), coef=(0.0,),
        intercept=float(np.log(p / (1 - p))), threshold=threshold, target_risk=TARGET_RISK,
        calibrated_on=(f"failtrace-lab {fingerprint}: calibration system (catalog-svc); pass-through: "
                       f"{k}/{n} answers correct" + (f", 95% upper bound on risk {upper:.1%}" if upper else "")),
        operating_points=points,
    )
    if path.exists() and not backup.exists():
        shutil.copyfile(path, backup)
    path.write_text(model.to_json(), encoding="utf-8")
    print(f"   only one class ({k}/{n} correct): saved a pass-through gate "
          f"({'accept all' if all_right else 'withhold all'}; risk upper bound {upper})")
    return {"base_fit": {key: v for key, v in fit.items() if key != "classes"}, "answered": n,
            "base_answer_accuracy": k / n if n else 0.0, "selected": "pass_through", "threshold": threshold,
            "risk_upper_bound_95": upper, "operating_points": list(points)}


def add_points_only(train, validation, calibration) -> int:
    n_total = len(calibration)
    for key in METHOD_KEYS:
        base, _, rows, y, groups = collect_rows(key, train, validation, calibration)
        path = PARAMS_DIR / f"reliability-{base.name}.json"
        current = load_model(base.name)
        if current is None or "calibration system" not in current.calibrated_on:
            print(f"== {base.name}: no calibration-system gate saved; skipped")
            continue
        p = cross_fit(rows, y, groups, current.feature_names)
        threshold, at, _ = threshold_for(p, y, n_total)
        if abs(threshold - current.threshold) > 5e-5:
            print(f"== {base.name}: recomputed default threshold {threshold:.4f} != saved {current.threshold:.4f};"
                  " refusing to write")
            return 1
        points = operating_points(p, y, n_total, current.threshold, at)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["operating_points"] = points
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        print(f"== {base.name}: " + "; ".join(
            f"{q['risk_target']:.0%} -> t {q['threshold']:.3f}, cov {q['coverage']:.3f}, risk {q['selective_risk']:.3f}"
            + ("" if q["feasible"] else " (infeasible)") for q in points))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--points", action="store_true", help="only add operating points to saved gates")
    args = ap.parse_args()
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fingerprint = dataset_fingerprint(records)
    train = [build_view(r) for r in records if r.split == "train"]
    validation = [build_view(r) for r in records if r.split == "validation"]
    calibration = [build_view(r) for r in records if r.split == "calibration"]
    print(f"train {len(train)}, validation {len(validation)}, calibration {len(calibration)} "
          "(test splits are not read)")
    if args.points:
        return add_points_only(train, validation, calibration)
    report = {"dataset": {"file": DATASET.name, "fingerprint": fingerprint}, "target_risk": TARGET_RISK,
              "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "methods": {}}

    for key in METHOD_KEYS:
        base, fit, rows, y, groups = collect_rows(key, train, validation, calibration)
        pool, pooled = calibration, False
        if len(set(y.tolist())) < 2:
            # Every answer on the calibration system was right (or wrong): nothing to fit. Pool in
            # validation (also never tested on) so the gate sees real errors. Disclosed in the params.
            print(f"== {base.name}: one class on the calibration system ({int(y.sum())}/{len(y)} correct); "
                  "pooling validation + calibration")
            pool, pooled = validation + calibration, True
            base, fit, rows, y, groups = collect_rows(key, train, validation, pool)
        n_total = len(pool)
        print(f"== {base.name}: answered {len(rows)}/{n_total} calibration incidents, "
              f"accuracy of answers {y.mean():.3f}")

        path = PARAMS_DIR / f"reliability-{base.name}.json"
        backup = PARAMS_DIR / f"reliability-{base.name}.indist.json"
        if len(set(y.tolist())) < 2:
            report["methods"][base.name] = save_pass_through(base, fit, rows, y, n_total, path, backup, fingerprint)
            continue

        scores: dict[str, dict] = {"base_score_only": {"aurc": aurc([r["features"]["raw_score"] for r in rows],
                                                                     y.tolist(), n_total)}}
        # A is the in-distribution gate. Once replaced, it lives in the backup; the saved file is then
        # fitted on this very split and would be scored in-sample.
        prior_path = backup if backup.exists() else path
        current = ReliabilityModel.from_json(prior_path.read_text(encoding="utf-8")) if prior_path.exists() else None
        if pooled:
            current = None  # A was thresholded on validation, so it would be scored in-sample on the pool
        if current is not None:
            p_a = np.array([current.probability(r["features"]) for r in rows])
            scores["A_current_gate"] = {"aurc": aurc(p_a.tolist(), y.tolist(), n_total),
                                        "at_current_threshold": {
                                            "coverage": float((p_a >= current.threshold).sum() / n_total),
                                            "selective_risk": float(1 - y[p_a >= current.threshold].mean())
                                            if (p_a >= current.threshold).any() else 0.0}}
        candidates = {n: f for n, f in CANDIDATES.items() if key != "rule_based" or "unseen_token_fraction" not in f}
        cross = {name: cross_fit(rows, y, groups, names) for name, names in candidates.items()}
        for name, p in cross.items():
            scores[name] = {"aurc": aurc(p.tolist(), y.tolist(), n_total)}
        print("   cross-fitted AURC on calibration system: "
              + ", ".join(f"{k} {v['aurc']:.3f}" for k, v in scores.items()))

        eligible = [n for n in scores if n != "base_score_only"]
        chosen = min(eligible, key=lambda n: (scores[n]["aurc"], len(candidates.get(n, FEATURE_NAMES))))
        entry = {"base_fit": {k: v for k, v in fit.items() if k != "classes"}, "answered": len(rows),
                 "base_answer_accuracy": float(y.mean()), "candidates": scores, "selected": chosen,
                 "pooled_with_validation": pooled}
        if chosen == "A_current_gate":
            print("   selected A: the in-distribution gate ranks best on the calibration system; unchanged")
            report["methods"][base.name] = entry
            continue

        threshold, at, policy = threshold_for(cross[chosen], y, n_total)
        points = operating_points(cross[chosen], y, n_total, threshold, at)
        names = candidates[chosen]
        x = np.array([[r["features"][n] for n in names] for r in rows])
        mean, scale, clf = _fit(x, y)
        model = ReliabilityModel(
            method=base.name, feature_names=names, mean=tuple(map(float, mean)), scale=tuple(map(float, scale)),
            coef=tuple(map(float, clf.coef_[0])), intercept=float(clf.intercept_[0]), threshold=threshold,
            target_risk=TARGET_RISK,
            calibrated_on=(f"failtrace-lab {fingerprint}: validation + calibration system (pooled: no errors on "
                           f"the calibration system alone), cross-fitted threshold" if pooled else
                           f"failtrace-lab {fingerprint}: calibration system (catalog-svc), cross-fitted threshold"),
            operating_points=tuple(points),
        )
        if path.exists() and not backup.exists():  # keep the first (in-distribution) gate, never overwrite it
            shutil.copyfile(path, backup)
        path.write_text(model.to_json(), encoding="utf-8")
        entry.update({"threshold": threshold, "threshold_policy": policy, "at_threshold": at,
                      "operating_points": points,
                      "cross_fitted_brier": float(np.mean((cross[chosen] - y) ** 2)),
                      "cross_fitted_ece": ece(cross[chosen], y),
                      "coefficients": dict(zip(names, map(float, clf.coef_[0]), strict=True)),
                      "in_distribution_params_kept_as": backup.name})
        report["methods"][base.name] = entry
        print(f"   selected {chosen}; threshold {threshold:.3f} [{policy}] -> calibration coverage "
              f"{at['coverage']:.3f}, risk {at['selective_risk']:.3f}; saved")

    out = ROOT / "evaluation" / "results" / f"calibration_system_{fingerprint}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
