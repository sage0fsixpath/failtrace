"""Calibrate the FailTrace-SLM reliability gate on the calibration-only system.

    backend\\.venv\\Scripts\\python training\\calibrate_slm.py --tag ft-v0.1s

Same protocol as ``calibrate_on_system.py`` (ADR-0007), applied to the fine-tuned model:

1. Input: the model's answers on the ``calibration`` split (``training/generate_slm.py``, with
   per-cause token probabilities). That system is never used for training, checkpoint choice or
   testing.
2. Each answer goes through ``parse_answer`` and the product verifier (``evaluate_slm.verified_answer``).
   Answers that survive are the gate's rows; the target is whether the answer is correct (same rule
   as evaluation).
3. Candidates are compared by **cross-fitted** AURC with family-grouped folds:
   - B: evidence-structure features;
   - E: the model's own category probability as log-odds (``score_logit``);
   - F: B + E;
   - D: score and margin only.
4. Threshold and operating points: as for the other gates (highest coverage with cross-fitted risk
   within each workspace preset).
5. The chosen gate is refitted on the whole split and saved as ``reliability-failtrace-slm.json``.

Test splits are never read here.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation", ROOT / "training"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import numpy as np  # noqa: E402
from calibrate_model import TARGET_RISK, ece  # noqa: E402
from calibrate_on_system import cross_fit, operating_points, threshold_for  # noqa: E402
from calibrate_shift_aware import _fit  # noqa: E402
from evaluate_slm import DATASET, GEN_DIR, SFT_DIR, verified_answer, visible_ids  # noqa: E402

from app.calibration.reliability import FEATURE_NAMES, PARAMS_DIR, ReliabilityModel  # noqa: E402
from baselines.pipeline import ABSTAIN, build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402
from metrics.rca_metrics import aurc  # noqa: E402

METHOD = "failtrace-slm"
CANDIDATES: dict[str, tuple[str, ...]] = {
    "B_evidence_features": FEATURE_NAMES,
    "E_model_probability": ("score_logit",),
    "F_evidence_plus_probability": (*FEATURE_NAMES, "score_logit"),
    "D_score_and_margin": ("raw_score", "margin"),
}


def correct(rec: IncidentRecord, predicted: str) -> bool:
    if rec.abstain:
        return False  # any answer on a healthy or incomplete incident is wrong
    if rec.subset == "multi_fault":
        return predicted in {rec.root_cause_category, *(a.category for a in rec.additional_root_causes)}
    return predicted == rec.root_cause_category


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="ft-v0.1s")
    ap.add_argument("--version", default="v0.6.0")
    args = ap.parse_args()

    gens = {g["incident_id"]: g for g in map(json.loads, (GEN_DIR / f"{args.tag}_calibration.jsonl")
                                             .read_text(encoding="utf-8").splitlines())}
    meta = json.loads((GEN_DIR / f"{args.tag}_calibration.meta.json").read_text(encoding="utf-8"))
    prompt_file = SFT_DIR / f"failtrace-sft-{args.version}-calibration.jsonl"
    prompts = {r["incident_id"]: r for r in map(json.loads, prompt_file.read_text(encoding="utf-8").splitlines())}
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fingerprint = dataset_fingerprint(records)
    calibration = [r for r in records if r.split == "calibration"]
    missing = [r.incident_id for r in calibration if r.incident_id not in gens]
    if missing:
        raise SystemExit(f"{len(missing)} calibration incidents have no generation; finish generate_slm.py first")

    rows = []
    for rec in calibration:
        g = gens[rec.incident_id]
        view = build_view(rec)
        v = verified_answer(g["text"], view, visible_ids(prompts[rec.incident_id]["messages"][1]["content"]),
                            g.get("cause_probs"))
        if v["predicted"] == ABSTAIN:
            continue
        rows.append({"family": rec.family_id, "correct": correct(rec, v["predicted"]), "features": v["features"]})
    n_total = len(calibration)
    y = np.array([r["correct"] for r in rows], dtype=int)
    groups = [r["family"] for r in rows]
    print(f"answered {len(rows)}/{n_total} calibration incidents after verification; "
          f"accuracy of answers {y.mean():.3f} ({len(y) - y.sum()} wrong)")

    scores = {"score_only_uncalibrated": {"aurc": aurc([r["features"]["raw_score"] for r in rows], y.tolist(),
                                                       n_total)}}
    cross = {name: cross_fit(rows, y, groups, names) for name, names in CANDIDATES.items()}
    for name, p in cross.items():
        scores[name] = {"aurc": aurc(p.tolist(), y.tolist(), n_total)}
    print("cross-fitted AURC (lower is better): " + ", ".join(f"{k} {v['aurc']:.4f}" for k, v in scores.items()))
    chosen = min(CANDIDATES, key=lambda n: (scores[n]["aurc"], len(CANDIDATES[n])))

    threshold, at, policy = threshold_for(cross[chosen], y, n_total)
    points = operating_points(cross[chosen], y, n_total, threshold, at)
    names = CANDIDATES[chosen]
    x = np.array([[r["features"][n] for n in names] for r in rows])
    mean, scale, clf = _fit(x, y)
    model = ReliabilityModel(
        method=METHOD, feature_names=names, mean=tuple(map(float, mean)), scale=tuple(map(float, scale)),
        coef=tuple(map(float, clf.coef_[0])), intercept=float(clf.intercept_[0]), threshold=threshold,
        target_risk=TARGET_RISK,
        calibrated_on=(f"failtrace-lab {fingerprint}: calibration system (catalog-svc), cross-fitted threshold; "
                       f"adapter {meta.get('adapter_sha256', '')[:12]}"),
        operating_points=tuple(points),
    )
    path = PARAMS_DIR / f"reliability-{METHOD}.json"
    path.write_text(model.to_json(), encoding="utf-8")
    report = {
        "dataset": {"file": DATASET.name, "fingerprint": fingerprint}, "generation": meta,
        "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "target_risk": TARGET_RISK,
        "answered": len(rows), "incidents": n_total, "answer_accuracy": float(y.mean()),
        "candidates": scores, "selected": chosen, "threshold": threshold, "threshold_policy": policy,
        "at_threshold": at, "operating_points": points,
        "cross_fitted_brier": float(np.mean((cross[chosen] - y) ** 2)), "cross_fitted_ece": ece(cross[chosen], y),
        "coefficients": dict(zip(names, map(float, clf.coef_[0]), strict=True)),
    }
    out = ROOT / "evaluation" / "results" / f"calibration_slm_{args.tag}_{fingerprint}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"selected {chosen}; threshold {threshold:.4f} [{policy}] -> calibration coverage {at['coverage']:.3f}, "
          f"risk {at['selective_risk']:.3f}")
    print("operating points: " + "; ".join(
        f"{q['risk_target']:.0%} -> t {q['threshold']:.3f}, cov {q['coverage']:.3f}, risk {q['selective_risk']:.3f}"
        + ("" if q["feasible"] else " (infeasible)") for q in points))
    print(f"-> {path.relative_to(ROOT)}\n-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
