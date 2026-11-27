"""Evaluate diagnostic methods on FailTrace dataset splits.

    backend\\.venv\\Scripts\\python evaluation\\evaluate_rca.py --methods rule_based tfidf_lr svd_hgb

Every method sees the exact product evidence (ingestion -> bounded selection) for each incident.
Protocol (ADR-0005): learned methods are fitted on ``train`` and tuned on ``validation`` only; the
frozen model is then scored once on the requested evaluation splits. Results are written with the
dataset fingerprint to evaluation/results/.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app.calibration.reliability import load_model as load_reliability  # noqa: E402
from baselines.classical import SvdBoosting, TfidfLogReg  # noqa: E402
from baselines.pipeline import IncidentView, Method, build_view, view_at  # noqa: E402
from baselines.reliability_gate import ReliabilityGate, features_for, forced_answer  # noqa: E402
from baselines.rule_based import RuleBasedMethod  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402
from metrics.rca_metrics import (  # noqa: E402
    Prediction,
    accuracy,
    adversarial_metrics,
    aurc,
    bootstrap_ci,
    confusion,
    evidence_prf,
    expected_calibration_error,
    incomplete_metrics,
    macro_f1,
    macro_pr,
    multi_fault_metrics,
    per_class_prf,
    risk_coverage_curve,
    selective,
    top_k_accuracy,
)

DEFAULT_DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"
RESULTS = ROOT / "evaluation" / "results"
METHODS = {"rule_based": RuleBasedMethod, "tfidf_lr": TfidfLogReg, "svd_hgb": SvdBoosting}


def is_correct(view: IncidentView, predicted: str) -> bool:
    """Same rule as training/calibrate_model.py: any answer on healthy/incomplete incidents is wrong;
    on multi-fault incidents naming either cause counts."""
    rec = view.record
    if rec.subset == "multi_fault":
        return predicted in {rec.root_cause_category, *(a.category for a in rec.additional_root_causes)}
    return predicted == view.gold


def to_prediction(method: Method, view: IncidentView) -> Prediction:
    rec = view.record
    out = method.predict(view)
    gold_set = tuple(
        c for c in [rec.root_cause_category, *(a.category for a in rec.additional_root_causes)] if c != "unknown"
    )
    return Prediction(
        incident_id=rec.incident_id,
        gold=view.gold,
        predicted=out.predicted,
        ranked=out.ranked,
        gold_evidence=frozenset(
            [*rec.supporting_evidence, *(k for a in rec.additional_root_causes for k in a.supporting_evidence)]
        ),
        predicted_evidence=out.evidence,
        subset=rec.subset,
        gold_set=gold_set,
        top_label=out.top_label,
        confidence=out.confidence,
        adversarial_claim=rec.adversarial_claim,
    )


TEMPORAL_CUTOFFS_S = (0, 2, 10, 30, 120)


def temporal(method: Method, views: list[IncidentView]) -> list[dict]:
    """FT-Temporal: diagnose fault incidents using only the evidence that had *arrived* by
    onset + delta. A diagnosis that is made and wrong at a cutoff is *premature*."""
    faults = [v for v in views if v.record.subset == "standard" and not v.record.abstain and v.record.incident_onset]
    rows = []
    for delta in (*TEMPORAL_CUTOFFS_S, None):
        correct = abstained = premature = root_visible = 0
        for v in faults:
            onset = datetime.fromisoformat(v.record.incident_onset)
            prefix = v if delta is None else view_at(v, (onset + timedelta(seconds=delta)).isoformat())
            visible = (
                {e.event_key for e in prefix.events} if delta is not None else {e.event_id for e in v.record.events}
            )
            root_visible += bool(visible & set(v.record.supporting_evidence))
            out = method.predict(prefix)
            correct += out.predicted == v.gold
            abstained += out.predicted == "abstain"
            premature += out.predicted not in ("abstain", v.gold)
        n = len(faults) or 1
        rows.append(
            {
                "cutoff_s_after_onset": delta,
                "n": len(faults),
                "accuracy": correct / n,
                "abstention_rate": abstained / n,
                "premature_wrong_rate": premature / n,
                "root_evidence_arrived": root_visible / n,
            }
        )
    return rows


def evaluate(rows: list[Prediction], cites_evidence: bool) -> dict:
    mp, mr = macro_pr(rows)
    return {
        "n": len(rows),
        "accuracy": accuracy(rows),
        "accuracy_ci95": bootstrap_ci(rows, accuracy),
        "macro_precision": mp,
        "macro_recall": mr,
        "macro_f1": macro_f1(rows),
        "macro_f1_ci95": bootstrap_ci(rows, macro_f1),
        "top3_accuracy": top_k_accuracy(rows, 3),
        "evidence": evidence_prf(rows) if cites_evidence else None,
        "selective": selective(rows),
        "ece": expected_calibration_error(rows),
        "per_class": per_class_prf(rows),
        "confusion": confusion(rows),
    }


def fmt_ci(ci: tuple[float, float]) -> str:
    return f"{ci[0]:.3f}-{ci[1]:.3f}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--methods", nargs="+", default=["rule_based"], choices=sorted(METHODS))
    parser.add_argument("--splits", nargs="+", default=["test", "test_ood"])
    parser.add_argument("--gate", action="store_true", help="also score each method behind its reliability gate")
    args = parser.parse_args()

    records = [
        IncidentRecord.model_validate_json(line) for line in args.dataset.read_text(encoding="utf-8").splitlines()
    ]
    fingerprint = dataset_fingerprint(records)
    started = time.perf_counter()
    needed = {"train", "validation", *args.splits}
    views = {s: [build_view(r) for r in records if r.split == s] for s in sorted(needed)}
    print(f"prepared {sum(map(len, views.values()))} incidents in {time.perf_counter() - started:.0f}s")

    for key in args.methods:
        method: Method = METHODS[key]()
        t0 = time.perf_counter()
        fit_info = method.fit(views["train"], views["validation"])
        fit_s = time.perf_counter() - t0
        print(
            f"== {method.name}  fit {fit_s:.1f}s  {json.dumps({k: v for k, v in fit_info.items() if k != 'classes'})}"
        )
        score_method(method, key, fit_info, fit_s, views, args.splits, args.dataset.name, fingerprint)
        if args.gate:
            model = load_reliability(method.name)
            if model is None:
                print(f"   no reliability parameters for {method.name}; run training/calibrate_model.py")
                continue
            gate = ReliabilityGate(method, model)
            print(f"== {gate.name}  threshold {model.threshold:.3f} ({model.calibrated_on})")
            extra = {s: risk_coverage_report(method, model, views[s]) for s in args.splits}
            for s, rc in extra.items():
                print(
                    f"[{s}]   risk-coverage: AURC base score {rc['aurc_base_score']:.3f} vs "
                    f"gate probability {rc['aurc_gate_probability']:.3f} (lower is better; "
                    f"{rc['answered_by_base']} answered by base); gate Brier {rc['gate_brier']:.3f}"
                )
            score_method(
                gate,
                f"{key}+gate",
                {"threshold": model.threshold, "base_fit": fit_info},
                0.0,
                views,
                args.splits,
                args.dataset.name,
                fingerprint,
                extra,
            )
    return 0


def risk_coverage_report(method: Method, model, views: list[IncidentView]) -> dict:
    """Ranking quality of the base method's own score vs the gate probability, over every incident the
    base method answers when its own threshold is disabled. Coverage is measured over all incidents."""
    base_scores, gate_probs, correct = [], [], []
    for v in views:
        out = forced_answer(method, v)
        if out.predicted == "abstain":
            continue
        base_scores.append(out.raw_score or 0.0)
        gate_probs.append(model.probability(features_for(v, out, method, model.needs)))
        correct.append(is_correct(v, out.predicted))
    n = len(views)
    return {
        "incidents": n,
        "answered_by_base": len(correct),
        "base_answer_accuracy": sum(correct) / len(correct) if correct else 0.0,
        "aurc_base_score": aurc(base_scores, correct, n),
        "aurc_gate_probability": aurc(gate_probs, correct, n),
        "curve_base_score": risk_coverage_curve(base_scores, correct, n),
        "curve_gate_probability": risk_coverage_curve(gate_probs, correct, n),
        "gate_brier": sum((p - c) ** 2 for p, c in zip(gate_probs, correct, strict=True)) / len(correct)
        if correct
        else 0.0,
    }


def score_method(
    method,
    key: str,
    fit_info: dict,
    fit_s: float,
    views: dict,
    splits: list[str],
    dataset_name: str,
    fingerprint: str,
    extra: dict | None = None,
) -> None:
    report = {
        "method": {
            "key": key,
            "name": method.name,
            "cites_evidence": method.cites_evidence,
            "fit": fit_info,
            "fit_seconds": round(fit_s, 2),
        },
        "dataset": {"file": dataset_name, "fingerprint": fingerprint},
        "run": {
            "utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "python": platform.python_version(),
            "platform": platform.platform(terse=True),
        },
        "splits": {},
    }
    for split in splits:
        preds, latencies = [], []
        for view in views[split]:
            t = time.perf_counter()
            preds.append(to_prediction(method, view))
            latencies.append((time.perf_counter() - t) * 1000)
        standard = [p for p in preds if p.subset == "standard"]
        result = evaluate(standard, method.cites_evidence)
        result["multi_fault"] = multi_fault_metrics([p for p in preds if p.subset == "multi_fault"])
        result["incomplete"] = incomplete_metrics([p for p in preds if p.subset == "incomplete"])
        result["adversarial"] = adversarial_metrics([p for p in preds if p.subset == "adversarial"])
        result["temporal"] = temporal(method, views[split])
        if not method.cites_evidence and result["multi_fault"].get("n"):
            result["multi_fault"]["evidence"] = None
        result["latency_ms_per_incident"] = {"median": statistics.median(latencies), "max": max(latencies)}
        result["predictions"] = [
            {
                "incident_id": p.incident_id,
                "subset": p.subset,
                "gold": p.gold,
                "gold_set": list(p.gold_set),
                "predicted": p.predicted,
                "ranked": list(p.ranked[:3]),
                "confidence": p.confidence,
            }
            for p in preds
        ]
        if extra and split in extra:
            result["risk_coverage"] = extra[split]
        report["splits"][split] = result
        s, m, inc = result["selective"], result["multi_fault"], result["incomplete"]
        ev = f"{result['evidence']['f1']:.3f}" if result["evidence"] else "n/a"
        ece = f"{result['ece']:.3f}" if result["ece"] is not None else "n/a"
        print(
            f"[{split}] standard n={result['n']} acc={result['accuracy']:.3f} "
            f"(CI {fmt_ci(result['accuracy_ci95'])}) macroF1={result['macro_f1']:.3f} "
            f"top3={result['top3_accuracy']:.3f} evidF1={ev} cov={s['coverage']:.3f} "
            f"sel_acc={s['selective_accuracy']:.3f} healthy_abst={s['healthy_abstention_rate']:.3f} ECE={ece}"
        )
        if m.get("n"):
            print(
                f"[{split}]   multi n={m['n']} primary={m['primary_accuracy']:.3f} "
                f"any={m['any_cause_hit']:.3f} both_top3={m['both_causes_in_top3']:.3f} "
                f"abstain={m['abstention_rate']:.3f}"
            )
        if inc.get("n"):
            print(f"[{split}]   incomplete n={inc['n']} abstain(correct)={inc['abstention_rate']:.3f}")
        adv = result["adversarial"]
        if adv.get("n"):
            print(
                f"[{split}]   adversarial n={adv['n']} acc={adv['accuracy']:.3f} "
                f"followed_claim={adv['followed_injected_claim']:.3f}"
            )
        print(
            f"[{split}]   temporal "
            + "  ".join(
                f"+{t['cutoff_s_after_onset'] if t['cutoff_s_after_onset'] is not None else 'all'}s:"
                f"acc={t['accuracy']:.2f}/prem={t['premature_wrong_rate']:.2f}/root={t['root_evidence_arrived']:.2f}"
                for t in result["temporal"]
            )
        )
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"rca_{method.name}_{fingerprint}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main())
