"""Candidate-evidence registry with measured usefulness (roadmap 2.1).

    backend\\.venv\\Scripts\\python evaluation\\evidence_registry.py

Every single-fault incident is regenerated from its own seed with the evidence probes switched on
(``failure_lab/probes.py``), so each artifact is collected while that incident's real fault is live.
The regenerated text must equal the stored text, otherwise the run stops.

* ``registry``: P(artifact shows a fault | cause) counted on **train** incidents only, next to the
  value MED assumed. This is the only part MED may be fitted on.
* ``outcomes``: the probe results of each held-out missing-evidence incident, used only to answer simulated requests
  in ``evaluate_med_measured.py``. test_ood and calibration use fault variants absent from train.

Results depend on the host: on Windows a closed port times out, on Linux it refuses at once.
"""

from __future__ import annotations

import hashlib
import json
import platform
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from collisions import wilson  # noqa: E402

from app.med.planner import DISCRIMINATORS, p_fault  # noqa: E402
from failure_lab.generate import generate_incident  # noqa: E402
from failure_lab.probes import PROBES, UNMEASURED, Collector, observing  # noqa: E402
from failure_lab.scenarios import SCENARIOS  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"
RESULTS = ROOT / "evaluation" / "results"
HELD_OUT = ("test", "test_ood", "calibration")


def probe_incident(system: str, scenario: str, run: int,
                   collector: Collector | None = None) -> tuple[str, dict[str, bool]]:
    """Regenerate one incident; returns the SHA-256 of its log text and its probe results. Only the
    injected fault is probed, not the harmless background errors around it."""
    spec, seen = SCENARIOS[scenario], []

    def inject(*args):
        with observing(collector) as sink:
            description = spec.inject(*args)
        seen.extend(sink)
        return description

    SCENARIOS[scenario] = replace(spec, inject=inject)
    try:
        text = generate_incident(system, scenario, run)["files"][0]["text"]
    finally:
        SCENARIOS[scenario] = spec
    if len(seen) != 1:
        raise RuntimeError(f"{system}/{scenario}/{run}: expected one probed fault, got {len(seen)}")
    return hashlib.sha256(text.encode()).hexdigest(), seen[0]


def _job(key: tuple[str, str, int]) -> tuple[str, dict[str, bool]]:
    return probe_incident(*key)


def build_registry(rows: list[tuple[str, dict[str, bool]]]) -> dict[str, dict[str, dict]]:
    """artifact -> cause -> hits, n, rate, Wilson interval, and the value MED assumed."""
    by_cause: dict[str, list[dict[str, bool]]] = defaultdict(list)
    for cause, seen in rows:
        by_cause[cause].append(seen)
    return {a: {c: {"hits": (k := sum(s[a] for s in seen)), "n": len(seen), "rate": round(k / len(seen), 4),
                    "ci95": wilson(k, len(seen)), "assumed": p_fault(a, c)}
                for c, seen in sorted(by_cause.items())} for a in PROBES}


def main() -> int:
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fp = dataset_fingerprint(records)
    # held out: only the incidents the simulation asks about, i.e. those with a missing-evidence variant
    needed = {r.incident_id.removesuffix("-noroot") for r in records if r.subset == "incomplete"
              and r.split in HELD_OUT}
    todo = [r for r in records if r.subset == "standard" and r.root_cause_category != "unknown"
            and (r.split == "train" or r.incident_id in needed)]
    keys = [(r.system, r.scenario, r.provenance.run) for r in todo]
    with ProcessPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_job, keys, chunksize=16))
    changed = [r.incident_id for r, (sha, _) in zip(todo, results, strict=True)
               if sha != hashlib.sha256(r.files[0].text.encode()).hexdigest()]
    if changed:
        raise SystemExit(f"{len(changed)} regenerated incidents differ from the dataset, e.g. {changed[:3]}")
    rows = [(r, seen) for r, (_, seen) in zip(todo, results, strict=True)]
    registry = build_registry([(r.root_cause_category, s) for r, s in rows if r.split == "train"])
    report = {
        "report": "candidate-evidence registry: measured P(artifact shows a fault | cause), train only",
        "dataset_fingerprint": fp, "platform": platform.platform(terse=True),
        "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "unmeasured": list(UNMEASURED),
        "registry": registry,
        "outcomes": {s: {r.incident_id: seen for r, seen in rows if r.split == s} for s in HELD_OUT},
    }
    out = RESULTS / f"evidence_registry_{fp}.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"{len(rows)} incidents probed, all identical to the dataset")
    causes = sorted(next(iter(registry.values())))
    for c in causes:
        shows = {a: registry[a][c]["rate"] for a in PROBES if registry[a][c]["rate"] > 0}
        design = [a for a in DISCRIMINATORS[c]]
        print(f"{c:28s} n={registry['trace_samples'][c]['n']:3d} measured {shows}  design {design}")
    for s in HELD_OUT:
        none = defaultdict(int)
        for r, seen in rows:
            none[r.root_cause_category] += r.split == s and not any(seen.values())
        print(f"[{s}] incidents where no artifact shows a fault: {({c: n for c, n in none.items() if n})}")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
