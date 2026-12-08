"""Why does retrained svd-hgboost still regress on the other test_ood categories (roadmap 1.3f)?

    backend\\.venv\\Scripts\\python evaluation\\svd_regression.py

1.3e showed the regression (0.674 -> 0.644) is the same with either wording of the settings check, so
the wording is not its cause. This script separates three other explanations, on train / validation
only for fitting and the unchanged test_ood "other categories" incidents for scoring:

* refit noise: the same fit on the same data, with other random seeds (TruncatedSVD and boosting);
* abstain threshold: the retrained model scored with the original model's threshold;
* hyperparameters: the retrained model fitted with the original model's grid choice only;
* shared basis: the original model's TF-IDF vocabulary and SVD basis kept frozen, only the boosting
  model (same hyperparameters) and its abstain threshold refitted on the instrumented data.

For each seed, the baseline model is fitted on the stored train data and the retrained model on the
same data with every env-var / config incident regenerated under ``config_validation_reworded``.
Writes ``evaluation/results/svd_regression_<fingerprint>.json``.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from evaluate_rca import DEFAULT_DATASET, RESULTS, is_correct  # noqa: E402
from instrumentation_experiment import SCENARIOS, paired_delta_ci, regenerate, verdict  # noqa: E402

from baselines import classical  # noqa: E402
from baselines.classical import SvdBoosting, _choose_threshold, incident_text  # noqa: E402
from baselines.pipeline import build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

PROFILE = "config_validation_reworded"
SEEDS = (1234, 1, 2, 3, 4)  # 1234 is the seed every stored result uses


def score(model: SvdBoosting, views: list, tau: float | None = None) -> list[str]:
    if tau is not None:
        saved, model.tau = model.tau, tau
        try:
            return [model.predict(v).predicted for v in views]
        finally:
            model.tau = saved
    return [model.predict(v).predicted for v in views]


def fit(views: dict, seed: int, grid: tuple | None = None) -> SvdBoosting:
    classical.SEED = seed
    m = SvdBoosting()
    if grid:
        m.GRID = grid
    m.fit(views["train"], views["validation"])
    return m


def frozen_basis(before: SvdBoosting, views: dict, seed: int) -> SvdBoosting:
    """Copy of ``before`` whose boosting model and threshold are refitted on ``views``; the TF-IDF
    vocabulary and the SVD basis stay the ones ``before`` learned on the stored data."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    def z(vs: list):
        return before.svd.transform(before.vec.transform([incident_text(v) for v in vs]))

    m = SvdBoosting()
    m.vec, m.svd, m.n_comp, m.lr = before.vec, before.svd, before.n_comp, before.lr
    m.clf = HistGradientBoostingClassifier(learning_rate=before.lr, max_iter=300, random_state=seed,
                                           class_weight="balanced", early_stopping=False)
    m.clf.fit(z(views["train"]), [v.training_label for v in views["train"]])
    m.classes = list(m.clf.classes_)
    m.tau = _choose_threshold(m.clf.predict_proba(z(views["validation"])), m.classes, views["validation"])
    return m


def main() -> int:
    records = [IncidentRecord.model_validate_json(x) for x in DEFAULT_DATASET.read_text(encoding="utf-8").splitlines()]
    fp = dataset_fingerprint(records)
    base = {s: [build_view(r) for r in records if r.split == s] for s in ("train", "validation")}
    swap = {r.incident_id: regenerate(r, PROFILE) for r in records
            if r.split in ("train", "validation") and r.scenario in SCENARIOS}
    inst = {s: [build_view(swap.get(r.incident_id, r)) for r in records if r.split == s]
            for s in ("train", "validation")}
    other = [build_view(r) for r in records
             if r.split == "test_ood" and r.subset == "standard" and r.scenario not in SCENARIOS]
    golds = [v.gold for v in other]
    tv = [build_view(regenerate(r, PROFILE)) for r in records  # target pair, instrumented: still fixed?
          if r.split == "test_ood" and r.subset == "standard" and r.scenario in SCENARIOS]

    def acc(preds: list[str]) -> list[bool]:
        return [is_correct(v, p) for v, p in zip(other, preds, strict=True)]

    runs = []
    for seed in SEEDS:
        before, after = fit(base, seed), fit(inst, seed)
        pb, pa = score(before, other), score(after, other)
        ok_b, ok_a = acc(pb), acc(pa)
        row = {
            "seed": seed,
            "before": {"svd_components": before.n_comp, "learning_rate": before.lr, "tau": before.tau},
            "after": {"svd_components": after.n_comp, "learning_rate": after.lr, "tau": after.tau},
            "accuracy_before": sum(ok_b) / len(ok_b),
            "accuracy_after": sum(ok_a) / len(ok_a),
            "delta_ci95": list(paired_delta_ci(ok_b, ok_a)),
            "abstain_before": pb.count("abstain"),
            "abstain_after": pa.count("abstain"),
        }
        row["verdict"] = verdict(tuple(row["delta_ci95"]))
        ok_tau = acc(score(after, other, tau=before.tau))  # retrained model, original threshold
        row["after_with_original_tau"] = sum(ok_tau) / len(ok_tau)
        if (after.n_comp, after.lr) != (before.n_comp, before.lr):
            same = fit(inst, seed, grid=((before.n_comp, before.lr),))
            ok_g = acc(score(same, other))
            row["after_with_original_hyperparameters"] = sum(ok_g) / len(ok_g)
        frozen = frozen_basis(before, inst, seed)
        ok_f = acc(score(frozen, other))
        row["after_frozen_basis"] = sum(ok_f) / len(ok_f)
        row["frozen_basis_delta_ci95"] = list(paired_delta_ci(ok_b, ok_f))
        row["frozen_basis_verdict"] = verdict(tuple(row["frozen_basis_delta_ci95"]))
        row["targets_frozen_basis"] = sum(is_correct(v, frozen.predict(v).predicted) for v in tv) / len(tv)
        row["targets_after"] = sum(is_correct(v, after.predict(v).predicted) for v in tv) / len(tv)
        if seed == SEEDS[0]:  # where the stored 1.3e number came from: which answers moved
            moved = Counter(f"{g}: {b} -> {a}" for g, b, a in zip(golds, pb, pa, strict=True) if b != a)
            row["changed_predictions"] = dict(moved.most_common())
            per_cat = {}
            for g in sorted(set(golds)):
                idx = [i for i, x in enumerate(golds) if x == g]
                per_cat[g] = {"n": len(idx), "before": sum(ok_b[i] for i in idx) / len(idx),
                              "after": sum(ok_a[i] for i in idx) / len(idx)}
            row["per_category"] = per_cat
        runs.append(row)
        print(f"seed {seed:5d}: {row['accuracy_before']:.3f} -> {row['accuracy_after']:.3f} "
              f"{[round(x, 3) for x in row['delta_ci95']]} {row['verdict']}  hp {row['before']} -> {row['after']}  "
              f"orig tau {row['after_with_original_tau']:.3f}  frozen basis {row['after_frozen_basis']:.3f} "
              f"{row['frozen_basis_verdict']}  targets after {row['targets_after']:.2f} / frozen "
              f"{row['targets_frozen_basis']:.2f}"
              + (f"  orig hp {row['after_with_original_hyperparameters']:.3f}"
                 if "after_with_original_hyperparameters" in row else ""))
    report = {"experiment": "svd-hgboost other-category regression after retraining with the check (1.3f)",
              "profile": PROFILE, "dataset_fingerprint": fp, "n_other_test_ood": len(other),
              "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "runs": runs}
    out = RESULTS / f"svd_regression_{fp}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
