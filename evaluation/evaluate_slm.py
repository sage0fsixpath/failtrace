"""Score FailTrace-SLM generations (stage 2 of the SLM evaluation; backend environment).

    backend\\.venv\\Scripts\\python evaluation\\evaluate_slm.py --tag ft-v0.1 --split validation

Stage 1 (``training/generate_slm.py``) wrote the model's raw answers. Here each answer goes through
the same path the product will use:

1. ``parse_answer`` (lenient JSON; unknown categories dropped; no valid cause -> abstain).
2. The product's deterministic ``verify_diagnosis`` against **only the events whose ids appear in
   that incident's prompt**. Citations of anything else are removed, injection-suspected events
   can't support a cause, and a top cause left with no valid evidence forces abstention.
3. The verified answer becomes a ``Prediction`` and is scored with the same metrics and the same
   standard / multi-fault / incomplete / adversarial breakdown as ``evaluate_rca.py``.

SLM-specific numbers are reported too: unusable outputs, answers cut off at the token limit,
citations removed by the verifier, verifier-forced abstentions and generated length.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from evaluate_rca import evaluate  # noqa: E402

from app.calibration.reliability import DERIVED_FEATURES, assess_and_gate, gate_features  # noqa: E402
from app.calibration.reliability import load_model as load_reliability  # noqa: E402
from app.evidence.verifier import verify_diagnosis  # noqa: E402
from app.inference.slm import cause_scores  # noqa: E402
from app.inference.slm_prompt import parse_answer  # noqa: E402
from app.schemas.diagnosis import DiagnosisOutput, Hypothesis  # noqa: E402
from baselines.pipeline import ABSTAIN, build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402
from metrics.rca_metrics import (  # noqa: E402
    Prediction,
    adversarial_metrics,
    incomplete_metrics,
    multi_fault_metrics,
)

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"
SFT_DIR = ROOT / "datasets" / "sft"
GEN_DIR = ROOT / "evaluation" / "results" / "generations"
RESULTS = ROOT / "evaluation" / "results"
_ID = re.compile(r"\bE\d{4,}\b")


def visible_ids(user_prompt: str) -> set[str]:
    """Event ids written in the prompt: the only ones the model could legitimately cite."""
    return set(_ID.findall(user_prompt))


def verified_answer(text: str, view, visible: set[str], probs: list[float] | None = None, gate=None,
                    risk_target: float | None = None) -> dict:
    """Parse + product verifier (+ the reliability gate if given), exactly as the product runs them.

    Returns predicted label, ranked list, cited evidence and diagnostics. ``gate_probability`` is set
    for every answer that reached the gate, accepted or not.
    """
    parsed = parse_answer(text)
    info = {"parse_ok": parsed is not None, "cited": 0, "removed": 0, "forced_abstain": False,
            "gate_probability": None, "withheld": False, "answer_before_gate": None, "features": None}
    if parsed is None:
        return {**info, "predicted": ABSTAIN, "ranked": (), "evidence": frozenset(), "causes": []}
    causes = parsed["causes"]
    ranked = tuple(dict.fromkeys([c["category"] for c in causes] + parsed["alternatives"]))
    if parsed["abstain"] or not causes:
        return {**info, "predicted": ABSTAIN, "ranked": ranked, "evidence": frozenset(), "causes": [],
                "missing": parsed["missing"]}
    aligned = probs if probs is not None and len(probs) == len(causes) else None
    scores = cause_scores(len(causes), aligned)
    hyps = [Hypothesis(category=c["category"], explanation="", score=scores[i],
                       supporting_evidence_ids=c["evidence"]) for i, c in enumerate(causes)]
    hyps += [Hypothesis(category=a, explanation="", score=0.0) for a in parsed["alternatives"]
             if a not in {c["category"] for c in causes}]
    out = DiagnosisOutput(incident_summary="", root_cause_hypotheses=hyps, uncertainty_level="medium",
                          supporting_evidence_ids=list(dict.fromkeys(k for c in causes for k in c["evidence"])))
    events = [e for e in view.shown if e.event_key in visible]
    checked, report = verify_diagnosis(out, events, view.line_counts)
    info["cited"] = sum(len(c["evidence"]) for c in causes)
    info["removed"] = info["cited"] - sum(len(h.supporting_evidence_ids) for h in checked.root_cause_hypotheses)
    info["forced_abstain"] = report.forced_abstain
    if checked.abstain:
        return {**info, "predicted": ABSTAIN, "ranked": ranked, "evidence": frozenset(), "causes": []}
    info["answer_before_gate"] = checked.root_cause_hypotheses[0].category.value
    info["features"] = gate_features(checked, view.shown, DERIVED_FEATURES)  # what any SLM gate would see
    if gate is not None:
        # As in the product controller: gate features come from all selected evidence (view.shown).
        checked, assessment = assess_and_gate(checked, view.shown, gate, risk_target=risk_target)
        if assessment is not None:
            info["gate_probability"] = assessment.probability
            info["withheld"] = not assessment.accepted
        if checked.abstain:
            return {**info, "predicted": ABSTAIN, "ranked": ranked, "evidence": frozenset(), "causes": []}
    top = checked.root_cause_hypotheses[0]
    return {**info, "predicted": top.category.value, "ranked": ranked,
            "evidence": frozenset(top.supporting_evidence_ids),
            "causes": [h.category.value for h in checked.root_cause_hypotheses if h.supporting_evidence_ids]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--split", default="validation")
    ap.add_argument("--version", default="v0.6.0")
    ap.add_argument("--gate", action="store_true", help="apply the saved FailTrace-SLM reliability gate")
    ap.add_argument("--risk-target", type=float, default=None, help="gate preset (default: the gate's own)")
    args = ap.parse_args()
    gate = load_reliability("failtrace-slm") if args.gate else None
    if args.gate and gate is None:
        raise SystemExit("no reliability-failtrace-slm.json; run training/calibrate_slm.py first")

    gen_path = GEN_DIR / f"{args.tag}_{args.split}.jsonl"
    gens = {g["incident_id"]: g for g in map(json.loads, gen_path.read_text(encoding="utf-8").splitlines())}
    meta = json.loads(gen_path.with_suffix(".meta.json").read_text(encoding="utf-8"))
    prompt_file = SFT_DIR / f"failtrace-sft-{args.version}-{args.split}.jsonl"
    prompts = {r["incident_id"]: r for r in map(json.loads, prompt_file.read_text(encoding="utf-8").splitlines())}
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fingerprint = dataset_fingerprint(records)
    records = [r for r in records if r.split == args.split and r.incident_id in gens]
    if len(records) < len(prompts):
        print(f"WARNING: only {len(records)} of {len(prompts)} prompts have generations; partial result")

    preds, diag, rows_out = [], [], []
    for rec in records:
        view = build_view(rec)
        g = gens[rec.incident_id]
        visible = visible_ids(prompts[rec.incident_id]["messages"][1]["content"])
        v = verified_answer(g["text"], view, visible, g.get("cause_probs"), gate, args.risk_target)
        gold_set = tuple(c for c in [rec.root_cause_category, *(a.category for a in rec.additional_root_causes)]
                         if c != "unknown")
        preds.append(Prediction(
            incident_id=rec.incident_id, gold=view.gold, predicted=v["predicted"], ranked=v["ranked"],
            gold_evidence=frozenset([*rec.supporting_evidence,
                                     *(k for a in rec.additional_root_causes for k in a.supporting_evidence)]),
            predicted_evidence=v["evidence"], subset=rec.subset, gold_set=gold_set,
            adversarial_claim=rec.adversarial_claim))
        diag.append({**v, "subset": rec.subset, "gold_set": gold_set, "finished": g["finished"],
                     "new_tokens": g["new_tokens"]})
        rows_out.append({"incident_id": rec.incident_id, "subset": rec.subset, "gold": view.gold,
                         "gold_set": list(gold_set), "predicted": v["predicted"], "ranked": list(v["ranked"][:3]),
                         "evidence": sorted(v["evidence"]), "parse_ok": v["parse_ok"],
                         "forced_abstain": v["forced_abstain"], "removed_citations": v["removed"],
                         "answer_before_gate": v["answer_before_gate"], "gate_probability": v["gate_probability"],
                         "withheld": v["withheld"], "cause_probs": g.get("cause_probs"), "raw": g["text"]})

    standard = [p for p in preds if p.subset == "standard"]
    result = evaluate(standard, cites_evidence=True)
    multi = [p for p in preds if p.subset == "multi_fault"]
    result["multi_fault"] = multi_fault_metrics(multi)
    if multi:
        md = [d for d in diag if d["subset"] == "multi_fault"]
        both = sum(set(d["gold_set"]) <= set(d["causes"]) for d in md)
        result["multi_fault"]["both_causes_verified"] = both / len(md)
    result["incomplete"] = incomplete_metrics([p for p in preds if p.subset == "incomplete"])
    result["adversarial"] = adversarial_metrics([p for p in preds if p.subset == "adversarial"])
    cited = sum(d["cited"] for d in diag)
    result["slm"] = {
        "incidents": len(diag),
        "unusable_output_rate": sum(not d["parse_ok"] for d in diag) / len(diag),
        "truncated_rate": sum(not d["finished"] for d in diag) / len(diag),
        "citations": cited,
        "citations_removed_by_verifier": sum(d["removed"] for d in diag),
        "citations_removed_rate": sum(d["removed"] for d in diag) / cited if cited else 0.0,
        "verifier_forced_abstentions": sum(d["forced_abstain"] for d in diag),
        "new_tokens_median": statistics.median(d["new_tokens"] for d in diag),
        "new_tokens_max": max(d["new_tokens"] for d in diag),
    }
    if gate is not None:
        # Withheld answers split by whether they would have been right (same rule as evaluate_rca.is_correct).
        def right(d: dict, rec_gold: str) -> bool:
            if d["subset"] == "multi_fault":
                return d["answer_before_gate"] in d["gold_set"]
            return d["answer_before_gate"] == rec_gold

        golds = {p.incident_id: p.gold for p in preds}
        held = [(d, r) for d, r in zip(diag, rows_out, strict=True) if d["withheld"]]
        reached = [d for d in diag if d["gate_probability"] is not None]
        result["gate"] = {
            "threshold": gate.threshold_for(args.risk_target),
            "risk_target": args.risk_target if args.risk_target is not None else gate.target_risk,
            "calibrated_on": gate.calibrated_on,
            "answers_reaching_gate": len(reached),
            "withheld": len(held),
            "withheld_would_have_been_right": sum(right(d, golds[r["incident_id"]]) for d, r in held),
        }
    result["predictions"] = rows_out
    key = f"slm:{args.tag}" + ("+gate" if gate is not None else "")
    report = {"method": {"key": key, "name": f"failtrace-slm:{args.tag}", "cites_evidence": True,
                         "generation": meta},
              "dataset": {"file": DATASET.name, "fingerprint": fingerprint},
              "run": {"utc": datetime.now(UTC).isoformat(timespec="seconds")},
              "splits": {args.split: result}}
    suffix = "" if gate is None else f"+gate{'' if args.risk_target is None else f'@{args.risk_target:g}'}"
    out = RESULTS / f"rca_slm-{args.tag}{suffix}_{args.split}_{fingerprint}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    s, m, inc, adv, slm = result["selective"], result["multi_fault"], result["incomplete"], result["adversarial"], \
        result["slm"]
    ci = result["accuracy_ci95"]
    print(f"[{args.split}] standard n={result['n']} acc={result['accuracy']:.3f} (CI {ci[0]:.3f}-{ci[1]:.3f}) "
          f"macroF1={result['macro_f1']:.3f} top3={result['top3_accuracy']:.3f} "
          f"evidF1={result['evidence']['f1']:.3f} cov={s['coverage']:.3f} sel_acc={s['selective_accuracy']:.3f} "
          f"healthy_abst={s['healthy_abstention_rate']:.3f}")
    if m.get("n"):
        print(f"[{args.split}]   multi n={m['n']} primary={m['primary_accuracy']:.3f} any={m['any_cause_hit']:.3f} "
              f"both_verified={m['both_causes_verified']:.3f} abstain={m['abstention_rate']:.3f}")
    if inc.get("n"):
        print(f"[{args.split}]   incomplete n={inc['n']} abstain(correct)={inc['abstention_rate']:.3f}")
    if adv.get("n"):
        print(f"[{args.split}]   adversarial n={adv['n']} acc={adv['accuracy']:.3f} "
              f"followed_claim={adv['followed_injected_claim']:.3f}")
    print(f"[{args.split}]   slm unusable={slm['unusable_output_rate']:.3f} truncated={slm['truncated_rate']:.3f} "
          f"citations_removed={slm['citations_removed_rate']:.3f} forced_abstain={slm['verifier_forced_abstentions']} "
          f"tokens median={slm['new_tokens_median']} max={slm['new_tokens_max']}")
    if gate is not None:
        gi = result["gate"]
        print(f"[{args.split}]   gate t={gi['threshold']:.3f} (risk {gi['risk_target']:.0%}): withheld {gi['withheld']}"
              f"/{gi['answers_reaching_gate']} answers, {gi['withheld_would_have_been_right']} of them right")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
