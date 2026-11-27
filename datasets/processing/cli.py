"""FailTrace dataset CLI. Run from the repository root with the backend virtualenv:

    backend\\.venv\\Scripts\\python datasets\\processing\\cli.py generate --runs 15
    backend\\.venv\\Scripts\\python datasets\\processing\\cli.py build
    backend\\.venv\\Scripts\\python datasets\\processing\\cli.py schema

Outputs go to datasets/processed/ (git-ignored); a small sample goes to datasets/samples/.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from failure_lab.generate import (  # noqa: E402
    generate_adversarial,
    generate_incident,
    generate_multi_fault,
    make_incomplete,
)
from failure_lab.scenarios import SCENARIOS  # noqa: E402
from failure_lab.systems import SYSTEMS  # noqa: E402
from ftdataset import DATASET_NAME, DATASET_VERSION  # noqa: E402
from ftdataset.build import build_record  # noqa: E402
from ftdataset.quality import QualityReport, assign_families, check_leakage, validate_record  # noqa: E402
from ftdataset.report import markdown_table, summarize  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402
from ftdataset.split import assign_splits  # noqa: E402

PROCESSED = ROOT / "datasets" / "processed"
RAW = PROCESSED / "lab_raw.jsonl"
DATASET = PROCESSED / f"{DATASET_NAME}-v{DATASET_VERSION}.jsonl"
REPORT = PROCESSED / f"{DATASET_NAME}-v{DATASET_VERSION}.report.json"
SAMPLE = ROOT / "datasets" / "samples" / f"{DATASET_NAME}-sample.jsonl"


INCOMPLETE_EVERY = 5  # one incomplete-evidence variant per 5 standard fault runs


def cmd_generate(runs: int, multi_runs: int, adversarial_runs: int) -> None:
    PROCESSED.mkdir(parents=True, exist_ok=True)
    counts = {"standard": 0, "multi_fault": 0, "incomplete": 0, "adversarial": 0}
    with RAW.open("w", encoding="utf-8") as fh:
        for system in SYSTEMS:
            for scenario in SCENARIOS:
                for run in range(runs):
                    inc = generate_incident(system, scenario, run)
                    fh.write(json.dumps(inc) + "\n")
                    counts["standard"] += 1
                    if not inc["abstain"] and run % INCOMPLETE_EVERY == 0:
                        fh.write(json.dumps(make_incomplete(inc)) + "\n")
                        counts["incomplete"] += 1
            for run in range(multi_runs):
                fh.write(json.dumps(generate_multi_fault(system, run)) + "\n")
                counts["multi_fault"] += 1
            for run in range(adversarial_runs):
                fh.write(json.dumps(generate_adversarial(system, run)) + "\n")
                counts["adversarial"] += 1
    print(f"generated {sum(counts.values())} raw incidents {counts} -> {RAW.relative_to(ROOT)}")


def build_dataset(raw_rows: list[dict]) -> tuple[list[IncidentRecord], QualityReport]:
    report = QualityReport()
    records = [build_record(r) for r in raw_rows]
    for r in records:
        report.errors += [f"{r.incident_id}: {e}" for e in validate_record(r)]
    assign_families(records, report)
    assign_splits(records, {name for name, s in SYSTEMS.items() if s.holdout},
                  calibration_systems={name for name, s in SYSTEMS.items() if s.calibration})
    report.errors += check_leakage(records)
    return records, report


def cmd_build() -> int:
    rows = [json.loads(line) for line in RAW.read_text(encoding="utf-8").splitlines() if line.strip()]
    records, report = build_dataset(rows)
    summary = summarize(records)
    summary.update({"dataset": DATASET_NAME, "version": DATASET_VERSION, "quality": {
        "errors": report.errors, "exact_duplicates": report.exact_duplicates,
        "near_duplicate_pairs": report.near_duplicate_pairs, "families": report.families}})
    REPORT.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if not report.ok:
        print("QUALITY CHECK FAILED:", *report.errors[:20], sep="\n  ")
        return 1
    with DATASET.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(r.model_dump_json() + "\n")
    # Sample: one train record per (subset, category) for standard, plus one multi-fault and one
    # incomplete example (small, redistributable with the repository).
    sample, seen = [], set()
    for r in records:
        key = (r.subset, r.root_cause_category if r.subset == "standard" else "")
        if r.split == "train" and key not in seen and len(r.events) <= 80:
            sample.append(r)
            seen.add(key)
    SAMPLE.write_text("".join(r.model_dump_json() + "\n" for r in sample), encoding="utf-8")
    print(f"built {len(records)} records, {report.families} families, "
          f"{report.near_duplicate_pairs} near-duplicate pairs, fingerprint {summary['fingerprint']}")
    print(markdown_table(summary))
    print(f"-> {DATASET.relative_to(ROOT)}, {REPORT.relative_to(ROOT)}, {SAMPLE.relative_to(ROOT)}")
    return 0


def cmd_schema() -> None:
    out = ROOT / "datasets" / "schemas" / "incident.schema.json"
    out.write_text(json.dumps(IncidentRecord.model_json_schema(), indent=2), encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="FailTrace dataset tooling")
    sub = parser.add_subparsers(dest="cmd", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--runs", type=int, default=50, help="standard runs per (system, scenario)")
    gen.add_argument("--multi-runs", type=int, default=60, help="multi-fault runs per system")
    gen.add_argument("--adversarial-runs", type=int, default=60, help="adversarial runs per system")
    sub.add_parser("build")
    sub.add_parser("schema")
    args = parser.parse_args()
    if args.cmd == "generate":
        cmd_generate(args.runs, args.multi_runs, args.adversarial_runs)
    elif args.cmd == "build":
        return cmd_build()
    else:
        cmd_schema()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
