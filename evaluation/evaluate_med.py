"""FailTrace-MED simulated evaluation on FT-Incomplete incidents (root-cause evidence removed).

    backend\\.venv\\Scripts\\python evaluation\\evaluate_med.py --splits test test_ood

Each incomplete incident starts from the rule baseline's ranking of what *is* in the logs. A policy
then requests up to ``--budget`` artifacts. A simulated responder answers each request with
"shows a fault" exactly when the artifact discriminates the hidden true cause in the lab's scenario
design, and "normal" otherwise. Policies compared (spec section 16):

* ``med``: utility = EIG / cost (this module);
* ``entropy_only``: EIG without cost;
* ``random``: a random unasked artifact (seeded);
* ``checklist``: a fixed order (cheapest first, a typical runbook);
* ``slm_missing``: the artifacts FailTrace-SLM listed as missing, in its order, then the checklist.
  This is the "LLM-only evidence requests" baseline, run only where SLM generations exist.

Scored: final top cause correct, requests used, total cost, success within budget.

**Read this result with its limitation in mind.** The simulated responder uses the same
discriminator table MED's observation model is built on (MED assumes 10% noise, the responder has
none). That favours information-based policies. It measures how efficiently each policy *uses* a
correct discriminator table, not how good the table is on real artifacts.
"""

from __future__ import annotations

import argparse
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

from app.calibration.reliability import load_model  # noqa: E402
from app.controller.pipeline import PipelineContext, diagnose_events  # noqa: E402
from app.inference.rule_based import RuleBasedDiagnoser  # noqa: E402
from app.inference.slm_prompt import parse_answer  # noqa: E402
from app.med.planner import (  # noqa: E402
    ARTIFACT_COSTS,
    DISCRIMINATORS,
    belief_from_ranking,
    cost_of,
    load_rank_hit,
    rank_requests,
    stop_reason,
    update,
)
from baselines.pipeline import build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"
CHECKLIST = sorted(ARTIFACT_COSTS, key=lambda a: (cost_of(a)[0], a))
POLICIES = ("med", "entropy_only", "random", "checklist", "slm_missing")


def choose(policy: str, belief, asked: list[str], rng: random.Random, slm_order: list[str]) -> str | None:
    left = [a for a in ARTIFACT_COSTS if a not in asked]
    if not left:
        return None
    if policy == "med":
        return rank_requests(belief, asked)[0].artifact
    if policy == "entropy_only":
        return rank_requests(belief, asked, use_cost=False)[0].artifact
    if policy == "random":
        return rng.choice(sorted(left))
    if policy == "slm_missing":
        return next((a for a in slm_order if a not in asked), None) or next(a for a in CHECKLIST if a not in asked)
    return next(a for a in CHECKLIST if a not in asked)


def simulate(policy: str, start, truth: str, budget: int, seed: int, slm_order: list[str]) -> dict:
    belief = dict(start)
    asked: list[str] = []
    cost = 0.0
    rng = random.Random(seed)
    while True:
        cands = rank_requests(belief, asked)
        # every policy stops on the same belief / budget / underdetermined rules
        if stop_reason(belief, cands, len(asked), budget) is not None:
            break
        artifact = choose(policy, belief, asked, rng, slm_order)
        if artifact is None:
            break
        asked.append(artifact)
        cost += cost_of(artifact)[0]
        belief = update(belief, artifact, artifact in DISCRIMINATORS.get(truth, ()))
    top = max(belief.items(), key=lambda kv: kv[1])
    return {"correct": top[0] == truth, "confident": top[1] >= 0.9, "requests": len(asked),
            "cost": round(cost, 4), "asked": asked}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--splits", nargs="+", default=["test", "test_ood"])
    ap.add_argument("--budget", type=int, default=3)
    args = ap.parse_args()
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fp = dataset_fingerprint(records)
    model = RuleBasedDiagnoser()
    gate = load_model(model.name)
    report = {"dataset": {"file": DATASET.name, "fingerprint": fp}, "budget": args.budget,
              "start_ranking": f"{model.name} {model.version} with its gate; or FailTrace-SLM v0.1 (+slm_belief)",
              "responder": "lab discriminator table, noise-free (see module docstring)",
              "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "splits": {}}
    for split in args.splits:
        gen = ROOT / "evaluation" / "results" / "generations" / f"ft-v0.1_{split}.jsonl"
        slm = {}
        if gen.exists():
            for g in map(json.loads, gen.read_text(encoding="utf-8").splitlines()):
                slm[g["incident_id"]] = parse_answer(g["text"]) or {"missing": [], "causes": [], "alternatives": [],
                                                                     "abstain": True}
        results: dict[str, list] = {}
        before, before_slm = [], []
        for rec in (r for r in records if r.split == split and r.subset == "incomplete"):
            view = build_view(rec)
            out = diagnose_events(list(view.events),
                                  PipelineContext(model=model, line_counts=view.line_counts, gate=gate))
            ranked = [h.category.value for h in out.diagnosis.root_cause_hypotheses]
            truth = rec.root_cause_category
            start = belief_from_ranking(ranked, load_rank_hit(model.name, out.diagnosis.abstain)["rank_hit"])
            before.append(max(start, key=start.get) == truth)
            seed = zlib.crc32(rec.incident_id.encode())
            s_parsed = slm.get(rec.incident_id)
            order = s_parsed["missing"] if s_parsed else []
            for p in POLICIES:
                if p == "slm_missing" and s_parsed is None:
                    continue
                results.setdefault(p, []).append(simulate(p, start, truth, args.budget, seed, order))
            if s_parsed is not None:  # same policies, starting from the SLM's own ranking
                s_ranked = list(dict.fromkeys([c["category"] for c in s_parsed["causes"]] + s_parsed["alternatives"]))
                s_start = belief_from_ranking(s_ranked, load_rank_hit("failtrace-slm", s_parsed["abstain"])["rank_hit"])
                before_slm.append(max(s_start, key=s_start.get) == truth)
                for p in ("med", "slm_missing"):
                    results.setdefault(f"{p}+slm_belief", []).append(
                        simulate(p, s_start, truth, args.budget, seed, order))
        summary = {"incidents": len(before), "top_correct_before_any_request": sum(before) / len(before),
                   "top_correct_before_any_request_slm_belief": sum(before_slm) / len(before_slm) if before_slm
                   else None}
        for p, rows in results.items():
            if not rows:
                continue
            ok = [r for r in rows if r["correct"] and r["confident"]]
            summary[p] = {
                "n": len(rows),
                "top_correct": sum(r["correct"] for r in rows) / len(rows),
                "confident_and_correct": len(ok) / len(rows),
                "confident_but_wrong": sum(r["confident"] and not r["correct"] for r in rows) / len(rows),
                "requests_mean": statistics.mean(r["requests"] for r in rows),
                "cost_mean": statistics.mean(r["cost"] for r in rows),
                "cost_per_confident_correct": (sum(r["cost"] for r in rows) / len(ok)) if ok else None,
            }
        report["splits"][split] = summary
        print(f"[{split}] incomplete n={summary['incidents']} correct before requests="
              f"{summary['top_correct_before_any_request']:.3f} (slm belief: "
              f"{summary['top_correct_before_any_request_slm_belief']})")
        for p in results:
            if p in summary:
                s = summary[p]
                cpc = "n/a" if s["cost_per_confident_correct"] is None else f"{s['cost_per_confident_correct']:.3f}"
                print(f"   {p:13s} n={s['n']:4d} correct={s['top_correct']:.3f} confident&correct="
                      f"{s['confident_and_correct']:.3f} confident-wrong={s['confident_but_wrong']:.3f} "
                      f"requests={s['requests_mean']:.2f} cost={s['cost_mean']:.3f} cost/success={cpc}")
    out = ROOT / "evaluation" / "results" / f"med_simulated_{fp}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
