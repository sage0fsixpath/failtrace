"""FailTrace-DTM offline evaluation: how early does each backend reach a reliable diagnosis?

    backend\\.venv\\Scripts\\python evaluation\\evaluate_dtm.py --splits test test_ood

For every standard fault incident, the product pipeline (selection -> diagnoser -> verifier ->
reliability gate) is replayed with the lab's **recorded** availability times (``available_at``),
so no availability is assumed. The pipeline never sees the label. The label is used only
afterwards, to score each replay:

* Time to Reliable Diagnosis (TRD): first checkpoint from which the answer is correct and stays
  correct to the end, in seconds after the lab's recorded onset. "Not reached" when the final
  answer is wrong or withheld.
* Time to first correct diagnosis, premature diagnosis rate (answers that differ from the final
  one), revisions per incident, and wrong answers given at any checkpoint.

Healthy incidents are replayed too. Any answer there, at any checkpoint, is a false alarm.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app.calibration.reliability import load_model  # noqa: E402
from app.controller.pipeline import PipelineContext, diagnose_events  # noqa: E402
from app.controller.studies import step_outcome  # noqa: E402
from app.dtm.replay import availability_index, choose_checkpoints, replay  # noqa: E402
from app.inference.rule_based import RuleBasedDiagnoser  # noqa: E402
from baselines.pipeline import build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"


def replay_incident(rec: IncidentRecord, ctx_for, max_checkpoints: int):
    view = build_view(rec)
    recorded = {e.event_id: datetime.fromisoformat(e.available_at) for e in rec.events if e.available_at}
    timed, notes = availability_index(list(view.events), recorded)
    ctx = ctx_for(view)
    return replay(timed, lambda visible: step_outcome(diagnose_events(visible, ctx)),
                  choose_checkpoints(timed, max_checkpoints), notes)


def summarise(rows: list[dict]) -> dict:
    n = len(rows)
    trd = [r["trd"] for r in rows if r["trd"] is not None]
    first = [r["first_correct"] for r in rows if r["first_correct"] is not None]
    return {
        "incidents": n,
        "reliable_diagnosis_reached": len(trd) / n if n else 0.0,
        "trd_seconds_median": statistics.median(trd) if trd else None,
        "trd_seconds_p90": sorted(trd)[int(0.9 * (len(trd) - 1))] if trd else None,
        "first_correct_seconds_median": statistics.median(first) if first else None,
        "premature_diagnosis_rate_mean": statistics.mean(r["premature_rate"] for r in rows) if rows else 0.0,
        "incidents_with_wrong_answer_at_some_checkpoint": sum(r["wrong_steps"] > 0 for r in rows) / n if n else 0.0,
        "revisions_mean": statistics.mean(r["revisions"] for r in rows) if rows else 0.0,
        "final_correct": sum(r["final_correct"] for r in rows) / n if n else 0.0,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--splits", nargs="+", default=["test", "test_ood"])
    ap.add_argument("--max-checkpoints", type=int, default=6)
    ap.add_argument("--no-gate", action="store_true", help="replay the ungated diagnoser")
    args = ap.parse_args()

    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fingerprint = dataset_fingerprint(records)
    model = RuleBasedDiagnoser()
    gate = None if args.no_gate else load_model(model.name)

    def ctx_for(view):
        return PipelineContext(model=model, line_counts=view.line_counts, gate=gate)

    report = {"dataset": {"file": DATASET.name, "fingerprint": fingerprint},
              "backend": f"{model.name} {model.version}", "gate": None if gate is None else gate.calibrated_on,
              "max_checkpoints": args.max_checkpoints, "run_utc": datetime.now(UTC).isoformat(timespec="seconds"),
              "splits": {}}
    for split in args.splits:
        faults, healthy = [], []
        for rec in (r for r in records if r.split == split and r.subset == "standard"):
            r = replay_incident(rec, ctx_for, args.max_checkpoints)
            onset = datetime.fromisoformat(rec.incident_onset) if rec.incident_onset else None
            if rec.abstain:
                healthy.append(any(s.outcome.diagnosis is not None for s in r.steps))
                continue
            m = r.metrics(onset=onset, gold=rec.root_cause_category)
            faults.append({
                "incident_id": rec.incident_id, "category": rec.root_cause_category,
                "trd": (m["time_to_reliable_diagnosis"] or {}).get("seconds_after_onset"),
                "first_correct": (m["first_correct"] or {}).get("seconds_after_onset"),
                "premature_rate": m["premature_diagnosis_rate"], "wrong_steps": len(m["wrong_diagnosis_steps"]),
                "revisions": m["revision_count"], "final_correct": m["final_diagnosis"] == rec.root_cause_category,
                "checkpoints": m["checkpoints"],
            })
        s = summarise(faults)
        s["healthy_incidents"] = len(healthy)
        s["healthy_false_alarm_at_any_checkpoint"] = sum(healthy) / len(healthy) if healthy else 0.0
        report["splits"][split] = {"summary": s, "incidents": faults}
        med = s["trd_seconds_median"]
        print(f"[{split}] faults n={s['incidents']} reliable={s['reliable_diagnosis_reached']:.3f} "
              f"TRD median={'n/a' if med is None else f'{med:.1f}s'} "
              f"first-correct median={s['first_correct_seconds_median']} "
              f"premature={s['premature_diagnosis_rate_mean']:.3f} "
              f"wrong-at-some-point={s['incidents_with_wrong_answer_at_some_checkpoint']:.3f} "
              f"revisions={s['revisions_mean']:.2f} | healthy n={len(healthy)} "
              f"false-alarm-any={s['healthy_false_alarm_at_any_checkpoint']:.3f}")
    tag = "gate" if gate is not None else "nogate"
    out = ROOT / "evaluation" / "results" / f"dtm_{model.name}+{tag}_{fingerprint}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
