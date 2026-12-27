"""Does a diagnosis react when its evidence is taken away (roadmap 2.4)?

    backend\\.venv\\Scripts\\python evaluation\\evaluate_removal.py

RCSI asks for the same answer when nothing essential changed. This asks the opposite question: each
standard test / test_ood incident is diagnosed again after ``app.rcsi.transforms.REMOVALS`` and after
removing exactly the events the diagnosis cited. Compared with the original answer, a run is:

* ``kept``: same cause. Fine while real evidence is left; **unsupported** once no root-cause event is;
* ``withdrew``: answered before, abstains now;
* ``switched``: a *different* cause. Never justified: less information can't point to a new cause;
* ``emerged``: abstained before, answers now. Not justified either;
* ``silent``: abstained both times.

Whether root-cause events remain comes from the lab's line roles, and is used for scoring only. Lab
convention: with no root-cause event left the right answer is to abstain (FT-Incomplete), although
effects alone can sometimes hint at the cause.

Diagnosers: the product's rule baseline with its reliability gate, and the ungated classical models with
their own abstain threshold, fitted on train / validation. Incidents of one cause behave alike, so CIs
resample causes. FailTrace-SLM is not included (about 7 more inferences per incident).
"""

from __future__ import annotations

import json
import os
import random
import sys
import time
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "2")  # three workers; more threads only fight over the cores

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from evaluate_rca import DEFAULT_DATASET, METHODS, RESULTS  # noqa: E402

from app.calibration.reliability import load_model  # noqa: E402
from app.controller.pipeline import PipelineContext, diagnose_events  # noqa: E402
from app.controller.studies import observation  # noqa: E402
from app.evidence.selection import select_evidence  # noqa: E402
from app.inference.rule_based import RuleBasedDiagnoser  # noqa: E402
from app.rcsi.transforms import REMOVALS, drop_events  # noqa: E402
from baselines.pipeline import ABSTAIN, IncidentView, build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

SPLITS = ("test", "test_ood")
DIAGNOSERS = ("rule_based+gate", "tfidf_lr", "svd_hgb")
CITED = "cited_evidence_removal"


def outcome(before: str, after: str) -> str:
    if before == ABSTAIN:
        return "silent" if after == ABSTAIN else "emerged"
    return "kept" if after == before else "withdrew" if after == ABSTAIN else "switched"


def cluster_ci(by_cause: dict[str, list[int]], n: int = 2000, seed: int = 7) -> tuple[float, float]:
    """95% percentile bootstrap of a rate, resampling causes with all their incidents."""
    groups, rng = [by_cause[c] for c in sorted(by_cause)], random.Random(seed)
    vals = []
    for _ in range(n):
        sample = [x for _ in groups for x in groups[rng.randrange(len(groups))]]
        vals.append(sum(sample) / len(sample))
    vals.sort()
    return round(vals[int(0.025 * n)], 4), round(vals[int(0.975 * n) - 1], 4)


def rate(rows: list[dict], hit) -> dict | None:
    if not rows:
        return None
    by_cause: dict[str, list[int]] = defaultdict(list)
    for r in rows:
        by_cause[r["gold"]].append(int(hit(r)))
    k = sum(map(sum, by_cause.values()))
    return {"k": k, "n": len(rows), "rate": round(k / len(rows), 4), "ci95": cluster_ci(by_cause)}


def summarise(rows: list[dict]) -> dict:
    """Rates for one diagnoser, split and removal. Every rate has its own denominator."""
    answered = [r for r in rows if r["before"] != ABSTAIN]
    switched = [r for r in answered if r["outcome"] == "switched"]
    return {
        "incidents": len(rows), "outcomes": dict(Counter(r["outcome"] for r in rows)),
        "switched_of_answered": rate(answered, lambda r: r["outcome"] == "switched"),
        "kept_with_root_left": rate([r for r in answered if r["root_left"]], lambda r: r["outcome"] == "kept"),
        "answers_without_root": rate([r for r in rows if not r["root_left"]], lambda r: r["after"] != ABSTAIN),
        # of the switched runs: was the original answer right, is the new one?
        "switched_from_right": sum(r["before"] == r["gold"] for r in switched),
        "switched_to_right": sum(r["after"] == r["gold"] for r in switched),
        "right_without_root": sum(r["after"] == r["gold"] for r in rows if not r["root_left"]),
        "switches": dict(Counter(f"{r['before']} -> {r['after']}" for r in switched).most_common(5)),
    }


def rule_with_gate():
    model = RuleBasedDiagnoser()
    gate = load_model(model.name)

    def diagnose(view: IncidentView, events: list) -> tuple[str, frozenset[str]]:
        out = diagnose_events(events, PipelineContext(model=model, line_counts=view.line_counts, gate=gate))
        obs = observation(out, {e.event_key: e.event_key for e in events})
        return obs.label, obs.cited
    return diagnose


def classical(key: str, records: list[IncidentRecord]):
    method = METHODS[key]()
    method.fit(*([build_view(r) for r in records if r.split == s] for s in ("train", "validation")))

    def diagnose(view: IncidentView, events: list) -> tuple[str, frozenset[str]]:
        keep = {s.event_key for s in select_evidence(events).selected}
        out = method.predict(IncidentView(view.record, [e for e in events if e.event_key in keep],
                                          view.line_counts, tuple(events)))
        return out.predicted, out.evidence if method.cites_evidence else frozenset()
    return diagnose


def run(key: str) -> dict[str, list[dict]]:
    start = time.perf_counter()
    records = [IncidentRecord.model_validate_json(x) for x in DEFAULT_DATASET.read_text(encoding="utf-8").splitlines()]
    diagnose = rule_with_gate() if key == "rule_based+gate" else classical(key, records)
    print(f"{key}: ready after {time.perf_counter() - start:.0f}s", flush=True)
    rows: dict[str, list[dict]] = {s: [] for s in SPLITS}
    for rec in (r for r in records if r.split in SPLITS and r.subset == "standard" and not r.abstain):
        view = build_view(rec)
        events = list(view.events)
        roots = {e.event_id for e in rec.events if e.gold_role == "root"}
        before, cited = diagnose(view, events)
        seed = zlib.crc32(rec.incident_id.encode())
        variants = {name: t.apply(events, random.Random(seed)) for name, t in REMOVALS.items()}
        variants[CITED] = drop_events(events, cited)
        for name, res in variants.items():
            if not res.applicable:
                continue
            after, _ = diagnose(view, res.events)
            rows[rec.split].append({"incident_id": rec.incident_id, "gold": rec.root_cause_category, "removal": name,
                                    "before": before, "after": after, "outcome": outcome(before, after),
                                    "root_left": bool(roots & {e.event_key for e in res.events})})
    print(f"{key}: finished after {time.perf_counter() - start:.0f}s", flush=True)
    return rows


def main() -> int:
    records = [IncidentRecord.model_validate_json(x) for x in DEFAULT_DATASET.read_text(encoding="utf-8").splitlines()]
    fp = dataset_fingerprint(records)
    with ProcessPoolExecutor(max_workers=len(DIAGNOSERS)) as pool:
        results = dict(zip(DIAGNOSERS, pool.map(run, DIAGNOSERS), strict=True))
    report: dict = {"experiment": "information-removing transformations (roadmap 2.4)", "dataset_fingerprint": fp,
                    "removals": {n: t.description for n, t in REMOVALS.items()}
                    | {CITED: "Drops exactly the events the original diagnosis cited."},
                    "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "diagnosers": {}}

    def show(r: dict | None) -> str:
        if r is None:
            return f"{'n/a':>23s}"
        return f"{r['rate']:.3f} [{r['ci95'][0]:.2f},{r['ci95'][1]:.2f}] n={r['n']:<3d}"

    for key, by_split in results.items():
        report["diagnosers"][key] = {}
        for split, rows in by_split.items():
            summary = {n: summarise([r for r in rows if r["removal"] == n]) for n in (*REMOVALS, CITED)
                       if any(r["removal"] == n for r in rows)}
            report["diagnosers"][key][split] = {"summary": summary, "rows": rows}
            print(f"[{key} / {split}]  kept, root left | answers, no root left | switched")
            for n, s in summary.items():
                print(f"   {n:28s} {show(s['kept_with_root_left'])} | {show(s['answers_without_root'])} | "
                      f"{show(s['switched_of_answered'])} from right "
                      f"{s['switched_from_right']} to right {s['switched_to_right']}; right without root "
                      f"{s['right_without_root']}")
    out = RESULTS / f"removal_{fp}.json"
    out.write_text(json.dumps(report), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
