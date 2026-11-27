"""FailTrace-RCSI offline evaluation: how stable is each backend, and does instability flag errors?

    backend\\.venv\\Scripts\\python evaluation\\evaluate_rcsi.py --splits test test_ood

Every standard incident (faults and healthy) is diagnosed with the product pipeline, then again
under each implemented label-preserving transformation, with a fixed seed per incident. Reported:

* mean RCSI and the share of incidents marked unstable;
* the flip rate of each transformation (how often it changed the root cause);
* the extended stability metrics;
* **whether instability is informative**: the accuracy of the original answer on stable vs unstable
  incidents. If unstable answers are wrong much more often, low RCSI is a useful warning.
  Labels are used only for this scoring, never by the pipeline.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import zlib
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app.calibration.reliability import load_model  # noqa: E402
from app.controller.pipeline import PipelineContext, diagnose_events  # noqa: E402
from app.controller.studies import observation  # noqa: E402
from app.inference.rule_based import RuleBasedDiagnoser  # noqa: E402
from app.rcsi.stability import ABSTAIN, Trial, summarise  # noqa: E402
from app.rcsi.transforms import EXTENDED, REGISTRY  # noqa: E402
from baselines.pipeline import build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--splits", nargs="+", default=["test", "test_ood"])
    ap.add_argument("--no-gate", action="store_true")
    args = ap.parse_args()

    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fingerprint = dataset_fingerprint(records)
    model = RuleBasedDiagnoser()
    gate = None if args.no_gate else load_model(model.name)
    report = {"dataset": {"file": DATASET.name, "fingerprint": fingerprint},
              "backend": f"{model.name} {model.version}", "gate": None if gate is None else gate.calibrated_on,
              "transformations": list(EXTENDED), "run_utc": datetime.now(UTC).isoformat(timespec="seconds"),
              "splits": {}}
    for split in args.splits:
        rows = []
        for rec in (r for r in records if r.split == split and r.subset == "standard"):
            view = build_view(rec)
            events = list(view.events)
            ctx = PipelineContext(model=model, line_counts=view.line_counts, gate=gate)
            original = observation(diagnose_events(events, ctx), {e.event_key: e.event_key for e in events})
            seed = zlib.crc32(rec.incident_id.encode())
            trials = []
            for i, name in enumerate(EXTENDED):
                res = REGISTRY[name].apply(events, random.Random(seed + i))
                if not res.applicable:
                    trials.append(Trial(name, False, res.note))
                    continue
                trials.append(Trial(name, True, res.note, observation(diagnose_events(res.events, ctx), res.key_map)))
            s = summarise(original, trials)
            gold = ABSTAIN if rec.abstain else rec.root_cause_category
            rows.append({"incident_id": rec.incident_id, "gold": gold, "original": original.label,
                         "correct": original.label == gold, "rcsi": s["rcsi"], "unstable": s["is_unstable"],
                         "evidence_stability": s.get("evidence_stability"),
                         "flips": [t["transformation"] for t in s.get("trials", []) if not t["agrees"]],
                         "applicable": s["valid_trials"]})
        scored = [r for r in rows if r["rcsi"] is not None]
        stable = [r for r in scored if not r["unstable"]]
        unstable = [r for r in scored if r["unstable"]]
        flips = Counter(f for r in scored for f in r["flips"])
        summary = {
            "incidents": len(rows), "scored": len(scored),
            "rcsi_mean": statistics.mean(r["rcsi"] for r in scored) if scored else None,
            "unstable_rate": len(unstable) / len(scored) if scored else None,
            "evidence_stability_mean": statistics.mean(r["evidence_stability"] for r in scored) if scored else None,
            "flips_by_transformation": dict(flips),
            "accuracy_when_stable": sum(r["correct"] for r in stable) / len(stable) if stable else None,
            "accuracy_when_unstable": sum(r["correct"] for r in unstable) / len(unstable) if unstable else None,
            "n_stable": len(stable), "n_unstable": len(unstable),
        }
        report["splits"][split] = {"summary": summary, "incidents": rows}
        acc_s, acc_u = summary["accuracy_when_stable"], summary["accuracy_when_unstable"]
        print(f"[{split}] n={len(scored)} RCSI mean={summary['rcsi_mean']:.3f} unstable={summary['unstable_rate']:.3f} "
              f"evidence-stability={summary['evidence_stability_mean']:.3f} | accuracy stable="
              f"{'n/a' if acc_s is None else f'{acc_s:.3f}'} (n={len(stable)}) unstable="
              f"{'n/a' if acc_u is None else f'{acc_u:.3f}'} (n={len(unstable)}) | flips {dict(flips)}")
    tag = "gate" if gate is not None else "nogate"
    out = ROOT / "evaluation" / "results" / f"rcsi_{model.name}+{tag}_{fingerprint}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
