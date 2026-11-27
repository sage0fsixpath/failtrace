"""Shift-aware reliability calibration for the learned backends (follows ADR-0007's negative result).

    backend\\.venv\\Scripts\\python training\\calibrate_shift_aware.py

Why: a gate fitted on in-distribution out-of-fold predictions saw ~3% errors and did not transfer to
the held-out system. Here the out-of-fold predictions come from *shifted* folds.

1. **Exception-variant folds (K=4).** Every (category, primary root exception type) pair in train is
   assigned to one fold, spreading each category's variants across folds. A fold's base model is
   trained without that fold, so it meets root exception types it has never seen, which mimics the
   held-out system's exception and vocabulary shift. Families and incomplete variants stay with their
   base incident; incidents without a root exception (healthy) are hashed by family.
2. **Candidates**, compared on the same shifted out-of-fold rows with cross-fitted probabilities
   (the gate for fold j is fitted on the other folds):
   - A: the existing in-distribution gate (applied as is);
   - B: shift-aware fit, base features;
   - C: shift-aware fit, plus ``unseen_token_fraction``.
   The candidate with the lowest cross-fitted AURC is selected. This uses train only.
3. **Threshold:** highest coverage with cross-fitted selective risk <= TARGET_RISK on the shifted rows.
4. The selected gate is refitted on all shifted rows and saved; the previous parameters are kept as
   ``*.indist-v1.json``. Validation is reported as an in-distribution sanity check. Test splits are
   never read.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation", ROOT / "training"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import numpy as np  # noqa: E402
from calibrate_model import TARGET_RISK, choose_threshold, ece, is_correct, make_method  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402

from app.calibration.reliability import FEATURE_NAMES, PARAMS_DIR, ReliabilityModel, load_model  # noqa: E402
from baselines.pipeline import ABSTAIN, IncidentView, build_view  # noqa: E402
from baselines.reliability_gate import features_for, forced_answer  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402
from metrics.rca_metrics import aurc  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"
K = 4
SEED = 1234
CANDIDATES = {
    "B_shift_base_features": FEATURE_NAMES,
    "C_shift_plus_unseen_tokens": (*FEATURE_NAMES, "unseen_token_fraction"),
    "D_shift_score_only": ("raw_score", "margin"),
}
MIN_COVERAGE = 0.05  # below this the risk target is treated as infeasible
WRONG_COST = 2.0  # fallback utility: correct answers - WRONG_COST * wrong answers


def primary_root_exception(rec: IncidentRecord) -> str | None:
    roots = [e for e in rec.events if e.gold_role == "root" and e.gold_fault in (0, None) and e.error_class]
    return roots[-1].error_class.rsplit(".", 1)[-1] if roots else None


def assign_folds(train: list[IncidentView]) -> tuple[list[int], dict]:
    by_id = {v.record.incident_id: v.record for v in train}
    def key_of(rec: IncidentRecord) -> tuple[str, str | None]:
        base = by_id.get(rec.derived_from, rec) if rec.derived_from else rec  # incomplete -> its base
        return base.root_cause_category, primary_root_exception(base)

    pairs: dict[str, set[str]] = defaultdict(set)
    for v in train:
        cat, exc = key_of(v.record)
        if exc:
            pairs[cat].add(exc)
    pair_fold: dict[tuple[str, str], int] = {}
    for ci, cat in enumerate(sorted(pairs)):
        if len(pairs[cat]) < 2:
            # Holding out a category's only variant would remove the class from training (an unseen
            # class, not a shift); such categories are assigned by family hash instead.
            continue
        for xi, exc in enumerate(sorted(pairs[cat])):
            pair_fold[(cat, exc)] = (ci + xi) % K  # spread each category's variants over folds

    family_fold: dict[str, int] = {}
    for v in sorted(train, key=lambda v: (v.record.derived_from is not None, v.record.incident_id)):
        rec = v.record
        if rec.family_id in family_fold:
            continue
        cat, exc = key_of(rec)
        family_fold[rec.family_id] = (pair_fold[(cat, exc)] if (cat, exc) in pair_fold else
                                      int(hashlib.sha256(rec.family_id.encode()).hexdigest(), 16) % K)
    folds = [family_fold[v.record.family_id] for v in train]
    return folds, {f"{c}:{e}": f for (c, e), f in sorted(pair_fold.items())}


def root_phrasing(rec: IncidentRecord) -> str | None:
    """The phrasing option the lab drew for the incident's first root-cause message (v0.5 side channel):
    the first ``pick`` made immediately before a root line."""
    root_lines = sorted(i for i, e in enumerate_root_lines(rec))
    if not root_lines:
        return None
    first = root_lines[0]
    at_root = [c for c in rec.generation_choices if c.line == first]
    # Prefer the message phrasing; some variants log a fixed message, so fall back to the fault variant.
    for kind in ("pick", "variant"):
        for c in at_root:
            if c.kind == kind:
                return f"{c.site}#{c.index}"
    return None


def enumerate_root_lines(rec: IncidentRecord):
    """(0-based line index, event) for the first line of every primary root event."""
    for e in rec.events:
        if e.gold_role == "root" and e.gold_fault in (0, None):
            yield e.line_start - 1, e


def assign_phrasing_folds(train: list[IncidentView]) -> tuple[list[int], dict]:
    """Leave-one-phrasing-out: within each category, the root-message phrasing options (and the sites
    that produced them) are spread over folds, so a fold's base model never saw that wording for that
    category's root cause. Categories with one phrasing in train, healthy incidents and anything
    without recorded choices are assigned by family hash. Incomplete variants follow their base."""
    by_id = {v.record.incident_id: v.record for v in train}

    def key_of(rec: IncidentRecord) -> tuple[str, str | None]:
        base = by_id.get(rec.derived_from, rec) if rec.derived_from else rec
        return base.root_cause_category, root_phrasing(base)

    options: dict[str, set[str]] = defaultdict(set)
    for v in train:
        cat, ph = key_of(v.record)
        if ph:
            options[cat].add(ph)
    key_fold: dict[tuple[str, str], int] = {}
    for ci, cat in enumerate(sorted(options)):
        if len(options[cat]) < 2:
            continue
        for xi, ph in enumerate(sorted(options[cat])):
            key_fold[(cat, ph)] = (ci + xi) % K

    family_fold: dict[str, int] = {}
    for v in sorted(train, key=lambda v: (v.record.derived_from is not None, v.record.incident_id)):
        rec = v.record
        if rec.family_id in family_fold:
            continue
        k = key_of(rec)
        family_fold[rec.family_id] = (key_fold[k] if k in key_fold else
                                      int(hashlib.sha256(rec.family_id.encode()).hexdigest(), 16) % K)
    return [family_fold[v.record.family_id] for v in train], {f"{c}|{p}": f for (c, p), f in sorted(key_fold.items())}


def shifted_rows(key: str, fixed: dict, train: list[IncidentView], validation: list[IncidentView],
                 folds: list[int]) -> list[dict]:
    rows = []
    for j in range(K):
        m = make_method(key, fixed)
        m.fit([v for v, f in zip(train, folds, strict=True) if f != j], validation)
        held = [v for v, f in zip(train, folds, strict=True) if f == j]
        answered = 0
        for v in held:
            out = forced_answer(m, v)
            if out.predicted == ABSTAIN:
                continue
            answered += 1
            feats = features_for(v, out, m, ("unseen_token_fraction",))
            rows.append({"fold": j, "correct": is_correct(v, out.predicted), "features": feats})
        acc = np.mean([r["correct"] for r in rows if r["fold"] == j]) if answered else float("nan")
        print(f"    shifted fold {j + 1}/{K}: {len(held)} held out, answered {answered}, "
              f"accuracy of answers {acc:.3f}")
    return rows


def _fit(x: np.ndarray, y: np.ndarray):
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale == 0] = 1.0
    clf = LogisticRegression(C=1.0, max_iter=5000, random_state=SEED).fit((x - mean) / scale, y)
    return mean, scale, clf


def cross_fit(rows: list[dict], names: tuple[str, ...]) -> np.ndarray:
    x = np.array([[r["features"][n] for n in names] for r in rows])
    y = np.array([r["correct"] for r in rows], dtype=int)
    fold = np.array([r["fold"] for r in rows])
    p = np.zeros(len(rows))
    for j in range(K):
        mean, scale, clf = _fit(x[fold != j], y[fold != j])
        p[fold == j] = clf.predict_proba((x[fold == j] - mean) / scale)[:, 1]
    return p


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--folds", choices=("exception", "phrasing"), default="phrasing")
    parser.add_argument("--dataset", type=Path, default=DATASET)
    args = parser.parse_args()
    records = [IncidentRecord.model_validate_json(x) for x in args.dataset.read_text(encoding="utf-8").splitlines()]
    fingerprint = dataset_fingerprint(records)
    train = [build_view(r) for r in records if r.split == "train"]
    validation = [build_view(r) for r in records if r.split == "validation"]
    if args.folds == "phrasing":
        folds, pair_folds = assign_phrasing_folds(train)
    else:
        folds, pair_folds = assign_folds(train)
    print(f"train {len(train)} incidents in {K} {args.folds} folds: "
          f"{[folds.count(j) for j in range(K)]} (test splits are not read)")
    report = {"dataset": {"file": args.dataset.name, "fingerprint": fingerprint}, "fold_mode": args.folds, "folds": K,
              "fold_keys": pair_folds,
              "target_risk": TARGET_RISK, "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "methods": {}}

    for key in ("tfidf_lr", "svd_hgb"):
        base = make_method(key)
        fixed = base.fit(train, validation)
        print(f"== {base.name}")
        rows = shifted_rows(key, fixed, train, validation, folds)
        y = np.array([r["correct"] for r in rows], dtype=int)
        n_total = len(train)
        scores: dict[str, dict] = {}

        old = load_model(base.name)  # candidate A: the existing in-distribution gate
        if old is not None and not old.needs:
            p_a = np.array([old.probability(r["features"]) for r in rows])
            scores["A_indistribution_gate"] = {"aurc": aurc(p_a.tolist(), y.tolist(), n_total)}
        raw = [r["features"]["raw_score"] for r in rows]
        scores["base_score_only"] = {"aurc": aurc(raw, y.tolist(), n_total)}
        cf = {}
        for name, names in CANDIDATES.items():
            cf[name] = cross_fit(rows, names)
            scores[name] = {"aurc": aurc(cf[name].tolist(), y.tolist(), n_total)}
        eligible = [n for n in scores if n != "base_score_only"]
        chosen = min(eligible, key=lambda n: (scores[n]["aurc"], len(CANDIDATES.get(n, FEATURE_NAMES))))
        print(f"   shifted OOF: {len(rows)} answered, base answer accuracy {y.mean():.3f}; cross-fitted AURC "
              + ", ".join(f"{k} {v['aurc']:.3f}" for k, v in scores.items()))
        if chosen == "A_indistribution_gate":
            print("   selected A: the existing in-distribution gate ranks best; parameters left unchanged")
            report["methods"][base.name] = {"candidates_cross_fitted": scores, "selected": chosen,
                                            "shifted_oof": {"rows": len(rows), "base_answer_accuracy": float(y.mean())}}
            continue
        p_sel = cf[chosen]
        threshold, at = choose_threshold(p_sel, y, n_total)
        policy = f"risk<={TARGET_RISK}"
        if at["coverage"] < MIN_COVERAGE:  # infeasible: fall back to the pre-declared utility rule
            policy = f"max(correct - {WRONG_COST}*wrong) (risk target infeasible)"
            best = max(sorted(set(np.round(p_sel, 4))),
                       key=lambda t: (y[p_sel >= t].sum() - WRONG_COST * (1 - y[p_sel >= t]).sum(), -t))
            acc = p_sel >= best
            threshold = float(best)
            at = {"coverage": int(acc.sum()) / n_total, "selective_risk": float(1 - y[acc].mean()),
                  "answered": int(acc.sum())}
        print(f"   selected {chosen}; threshold {threshold:.3f} [{policy}] -> shifted-OOF coverage "
              f"{at['coverage']:.3f}, risk {at['selective_risk']:.3f}")

        names = CANDIDATES[chosen]
        x = np.array([[r["features"][n] for n in names] for r in rows])
        mean, scale, clf = _fit(x, y)
        model = ReliabilityModel(
            method=base.name, feature_names=names, mean=tuple(map(float, mean)), scale=tuple(map(float, scale)),
            coef=tuple(map(float, clf.coef_[0])), intercept=float(clf.intercept_[0]), threshold=threshold,
            target_risk=TARGET_RISK,
            calibrated_on=(f"failtrace-lab {fingerprint}: shift-aware OOF train ({K} exception-variant folds), "
                           "cross-fitted threshold"),
        )
        path = PARAMS_DIR / f"reliability-{base.name}.json"
        backup = PARAMS_DIR / f"reliability-{base.name}.indist-v1.json"
        if path.exists() and not backup.exists():
            shutil.copyfile(path, backup)
        path.write_text(model.to_json(), encoding="utf-8")

        # In-distribution sanity check on validation with the full-train base model.
        val_p, val_y = [], []
        for v in validation:
            out = forced_answer(base, v)
            if out.predicted == ABSTAIN:
                continue
            val_p.append(model.probability(features_for(v, out, base, model.needs)))
            val_y.append(is_correct(v, out.predicted))
        val_p_arr, val_y_arr = np.array(val_p), np.array(val_y, dtype=int)
        acc_mask = val_p_arr >= threshold
        report["methods"][base.name] = {
            "base_fit": {k: v for k, v in fixed.items() if k != "classes"},
            "shifted_oof": {"rows": len(rows), "base_answer_accuracy": float(y.mean()),
                            "per_fold_accuracy": {j: float(y[np.array([r["fold"] for r in rows]) == j].mean())
                                                  for j in range(K)}},
            "candidates_cross_fitted": scores, "selected": chosen, "threshold": threshold, "threshold_policy": policy,
            "at_threshold": at,
            "shifted_brier": float(np.mean((cf[chosen] - y) ** 2)), "shifted_ece": ece(cf[chosen], y),
            "validation_sanity": {"coverage": float(acc_mask.sum() / len(validation)),
                                  "selective_risk": float(1 - val_y_arr[acc_mask].mean()) if acc_mask.any() else 0.0},
            "coefficients": dict(zip(names, map(float, clf.coef_[0]), strict=True)),
        }
        vs = report["methods"][base.name]["validation_sanity"]
        print(f"   validation (in-distribution) sanity: coverage {vs['coverage']:.3f}, risk {vs['selective_risk']:.3f}")

    out = ROOT / "evaluation" / "results" / f"calibration_shift_{args.folds}_{fingerprint}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
