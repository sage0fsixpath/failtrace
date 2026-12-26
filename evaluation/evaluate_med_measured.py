"""MED refitted on measured evidence, against its assumed table and simpler baselines (roadmap 2.2, 2.3).

    backend\\.venv\\Scripts\\python evaluation\\evidence_registry.py
    backend\\.venv\\Scripts\\python evaluation\\evaluate_med_measured.py

``evaluate_med.py`` answers a request from the same design table MED plans with, so it is partly
circular. Here a request is answered with what the real probe showed on that very incident, and the
refitted table comes from train incidents only. test_ood and calibration use other fault variants.

All policies start from the rule baseline's ranking, may ask for the nine measurable artifacts, and
stop on the same rules (belief, budget, nothing left worth asking):

* ``med_assumed`` / ``eig_assumed``: the shipped 0.9 / 0.1 table, with / without cost;
* ``med_measured`` / ``eig_measured``: the measured table, with / without cost. EIG on the current
  belief is greedy conditional mutual information, chosen adaptively;
* ``greedy_measured``: the artifact with the highest expected top belief;
* ``static_cmi``: a fixed order, forward-selected by conditional mutual information from a uniform prior;
* ``slm_missing``, ``checklist``, ``random`` (20 seeds): as in evaluate_med.py, updated with the
  measured table.

* ``med_assumed_choice``: asks what ``med_assumed`` would ask, but reads the answers with the measured
  table. It separates choosing better artifacts from interpreting them better.

Probe results are almost identical within a cause, so incidents are not independent: the CI of each
paired difference resamples whole causes, not incidents.

Rates are smoothed as (hits + 1) / (n + 2), fixed before any held-out result was seen. Causes the lab
does not simulate keep the assumed values.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import random
import statistics
import sys
import zlib
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from evidence_registry import DATASET, HELD_OUT, RESULTS  # noqa: E402
from instrumentation_experiment import verdict  # noqa: E402

from app.calibration.reliability import load_model  # noqa: E402
from app.controller.pipeline import PipelineContext, diagnose_events  # noqa: E402
from app.inference.rule_based import RuleBasedDiagnoser  # noqa: E402
from app.inference.slm_prompt import parse_answer  # noqa: E402
from app.med.planner import (  # noqa: E402
    CATEGORIES,
    belief_from_ranking,
    cost_of,
    entropy,
    load_rank_hit,
    p_fault,
    rank_requests,
    stop_reason,
    update,
)
from baselines.pipeline import build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

BUDGET = 3
RANDOM_SEEDS = 20
POLICIES = ("med_assumed", "eig_assumed", "med_assumed_choice", "med_measured", "eig_measured",
            "greedy_measured", "static_cmi", "slm_missing", "checklist", "random")
Table = dict[str, dict[str, float]]


def measured_table(registry: dict) -> Table:
    return {a: {c: (rows[c]["hits"] + 1) / (rows[c]["n"] + 2) if c in rows else p_fault(a, c) for c in CATEGORIES}
            for a, rows in registry.items()}


def assumed_table(registry: dict) -> Table:
    return {a: {c: p_fault(a, c) for c in CATEGORIES} for a in registry}


def static_order(table: Table, prior: dict[str, float], k: int) -> list[str]:
    """Forward selection by I(cause; artifact | artifacts already chosen), then the rest by cost."""
    chosen: list[str] = []
    for _ in range(k):
        def remaining(artifact: str) -> float:  # expected entropy after observing chosen + artifact
            arts, total = [*chosen, artifact], 0.0
            for obs in itertools.product((True, False), repeat=len(arts)):
                joint = dict(prior)
                for a, o in zip(arts, obs, strict=True):
                    joint = {c: p * (table[a][c] if o else 1 - table[a][c]) for c, p in joint.items()}
                mass = sum(joint.values())
                total += mass * entropy({c: p / mass for c, p in joint.items()})
            return total
        chosen.append(min((a for a in table if a not in chosen), key=lambda a: (round(remaining(a), 9), a)))
    return chosen + sorted((a for a in table if a not in chosen), key=lambda a: (cost_of(a)[0], a))


def cause_cluster_ci(golds: list[str], before: list[bool], after: list[bool], n: int = 2000,
                     seed: int = 7) -> tuple[float, float]:
    """95% percentile bootstrap of mean(after) - mean(before), resampling causes with all their incidents."""
    by_cause: dict[str, list[int]] = {}
    for g, b, a in zip(golds, before, after, strict=True):
        by_cause.setdefault(g, []).append(int(a) - int(b))
    groups, rng = [by_cause[c] for c in sorted(by_cause)], random.Random(seed)
    vals = []
    for _ in range(n):
        sample = [d for _ in groups for d in groups[rng.randrange(len(groups))]]
        vals.append(sum(sample) / len(sample))
    vals.sort()
    return vals[int(0.025 * n)], vals[int(0.975 * n) - 1]


def expected_top(belief: dict[str, float], artifact: str, table: Table) -> float:
    return sum(max(p * (table[artifact][c] if shows else 1 - table[artifact][c]) for c, p in belief.items())
               for shows in (True, False))


def simulate(policy: str, start: dict[str, float], truth: str, outcome: dict[str, bool], table: Table,
             order: list[str], seed: int = 0, choice_table: Table | None = None) -> dict:
    """``order`` is the fixed request order for the non-adaptive policies. ``choice_table`` picks the
    artifacts when it differs from ``table``, which interprets the answers."""
    belief, asked, rng = dict(start), [], random.Random(seed)
    chooser = dict(start)  # the belief the artifacts are chosen with
    while True:
        cands = rank_requests(chooser, asked, use_cost=policy.startswith("med"), table=choice_table or table)
        if stop_reason(chooser, sorted(cands, key=lambda c: -c.eig_bits), len(asked), BUDGET):
            break
        left = [c.artifact for c in cands]
        if policy.startswith(("med", "eig")):
            pick = left[0]
        elif policy == "greedy_measured":
            pick = max(sorted(left), key=lambda a: round(expected_top(belief, a, table), 9))
        elif policy == "random":
            pick = rng.choice(sorted(left))
        else:
            pick = next(a for a in order if a in left)
        asked.append(pick)
        belief = update(belief, pick, outcome[pick], table)
        chooser = update(chooser, pick, outcome[pick], choice_table or table)
    top = max(belief, key=belief.get)
    return {"correct": top == truth, "confident": belief[top] >= 0.9, "asked": asked,
            "cost": round(sum(cost_of(a)[0] for a in asked), 4)}


def main() -> int:
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fp = dataset_fingerprint(records)
    source = RESULTS / f"evidence_registry_{fp}.json"
    reg = json.loads(source.read_text(encoding="utf-8"))
    measured, assumed = measured_table(reg["registry"]), assumed_table(reg["registry"])
    checklist = sorted(measured, key=lambda a: (cost_of(a)[0], a))
    cmi = static_order(measured, {c: 1 / len(CATEGORIES) for c in CATEGORIES}, BUDGET)
    model = RuleBasedDiagnoser()
    gate = load_model(model.name)
    report: dict = {"experiment": "MED on measured evidence (roadmap 2.2, 2.3)", "dataset_fingerprint": fp,
                    "manifest": {source.name: hashlib.sha256(source.read_bytes()).hexdigest()},
                    "platform": reg["platform"], "budget": BUDGET, "static_cmi_order": cmi,
                    "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "splits": {}}
    print("static CMI order:", cmi[:BUDGET])
    for split in HELD_OUT:
        rows = [r for r in records if r.split == split and r.subset == "incomplete"]
        gen = RESULTS / "generations" / f"ft-v0.1_{split}.jsonl"
        shown, before = [], []
        slm = {g["incident_id"]: (parse_answer(g["text"]) or {"missing": []})["missing"]
               for g in map(json.loads, gen.read_text(encoding="utf-8").splitlines())} if gen.exists() else None
        runs: dict[str, list[dict]] = {p: [] for p in POLICIES if p != "slm_missing" or slm is not None}
        for rec in rows:
            view = build_view(rec)
            d = diagnose_events(list(view.events), PipelineContext(model=model, line_counts=view.line_counts,
                                                                   gate=gate)).diagnosis
            start = belief_from_ranking([h.category.value for h in d.root_cause_hypotheses],
                                        load_rank_hit(model.name, d.abstain)["rank_hit"])
            truth = rec.root_cause_category
            outcome = reg["outcomes"][split][rec.incident_id.removesuffix("-noroot")]
            before.append(max(start, key=start.get) == truth)
            shown.append(any(outcome.values()))
            for p in runs:
                order = {"static_cmi": cmi, "checklist": checklist,
                         "slm_missing": [*(slm or {}).get(rec.incident_id, []), *checklist]}.get(p, [])
                table = assumed if p.endswith("assumed") else measured
                if p == "random":
                    base = zlib.crc32(rec.incident_id.encode())
                    many = [simulate(p, start, truth, outcome, table, order, base + i) for i in range(RANDOM_SEEDS)]
                    runs[p].extend(many)
                else:
                    runs[p].append({"incident_id": rec.incident_id, "gold": truth,
                                    **simulate(p, start, truth, outcome, table, order,
                                               choice_table=assumed if p == "med_assumed_choice" else None)})
        ref = [r["correct"] for r in runs["med_assumed"]]
        out: dict = {"incidents": len(rows), "correct_before_any_request": statistics.mean(before),
                     "some_artifact_shows_the_fault": statistics.mean(shown), "policies": {}}
        print(f"[{split}] n={len(rows)} correct before {out['correct_before_any_request']:.3f}; "
              f"an artifact shows the fault in {out['some_artifact_shows_the_fault']:.3f}")
        for p, res in runs.items():
            s = {"correct": statistics.mean(r["correct"] for r in res),
                 "confident_and_correct": statistics.mean(r["confident"] and r["correct"] for r in res),
                 "confident_but_wrong": statistics.mean(r["confident"] and not r["correct"] for r in res),
                 "requests_mean": statistics.mean(len(r["asked"]) for r in res),
                 "cost_mean": statistics.mean(r["cost"] for r in res)}
            if p not in ("random", "med_assumed"):
                ci = cause_cluster_ci([r["gold"] for r in res], ref, [r["correct"] for r in res])
                s["delta_vs_med_assumed"] = s["correct"] - statistics.mean(ref)
                s["delta_ci95"], s["verdict"] = list(ci), verdict(ci)
            if p != "random":
                hit = {r["gold"]: [0, 0] for r in res}
                for r in res:
                    hit[r["gold"]][0] += r["correct"]
                    hit[r["gold"]][1] += 1
                s["correct_by_cause"] = {c: f"{k}/{n}" for c, (k, n) in sorted(hit.items())}
                s["incidents"] = res
            out["policies"][p] = s
            tail = f"  vs shipped {s['delta_vs_med_assumed']:+.3f} {[round(x, 3) for x in ci]} {s['verdict']}" \
                if "verdict" in s else ""
            print(f"   {p:18s} correct={s['correct']:.3f} confident-right={s['confident_and_correct']:.3f} "
                  f"confident-wrong={s['confident_but_wrong']:.3f} "
                  f"requests={s['requests_mean']:.2f} cost={s['cost_mean']:.3f}{tail}")
        report["splits"][split] = out
    path = RESULTS / f"med_measured_{fp}.json"
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"-> {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
