"""Fit MED's empirical rank-hit tables: how often the true cause is ranked 1st/2nd/3rd by a backend.

    backend\\.venv\\Scripts\\python training\\fit_med_belief.py

* rule-based baseline: measured on ``train`` (it isn't trained, so train is just held-in lab data);
* FailTrace-SLM: measured on ``validation`` generations (it was trained on ``train``, so train
  rankings would be memorised and too optimistic).

Only fault incidents count, because MED distributes belief over root causes. Output:
``backend/app/med/params/belief-<backend>.json``. Test splits are never read.
"""

from __future__ import annotations

import json
import sys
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
from app.med.planner import PARAMS_DIR  # noqa: E402
from baselines.pipeline import build_view  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

DATASET = ROOT / "datasets" / "processed" / "failtrace-lab-v0.6.0.jsonl"
RANKS = 3


def table(positions: list[int | None], source: str, fingerprint: str) -> dict:
    n = len(positions)
    hits = [sum(1 for p in positions if p == r) / n for r in range(RANKS)]
    return {"rank_hit": [round(h, 4) for h in hits], "not_in_top": round(1 - sum(hits), 4), "incidents": n,
            "source": source, "dataset_fingerprint": fingerprint,
            "fitted_utc": datetime.now(UTC).isoformat(timespec="seconds")}


def main() -> int:
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    fp = dataset_fingerprint(records)
    PARAMS_DIR.mkdir(parents=True, exist_ok=True)

    def pos(ranked: list[str], truth: str) -> int | None:
        return ranked.index(truth) if truth in ranked[:RANKS] else None

    def save(name: str, by_state: dict[str, list[int | None]], source: str) -> None:
        # MED runs after a diagnosis was answered or withheld; the ranking means different things in each.
        out = {state: table(p, f"{source}; {state}", fp) for state, p in by_state.items() if p}
        (PARAMS_DIR / f"belief-{name}.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
        for state, t in out.items():
            print(f"{name} [{state}]: {t['rank_hit']} not-in-top {t['not_in_top']} (n={t['incidents']})")

    model = RuleBasedDiagnoser()
    gate = load_model(model.name)
    by_state: dict[str, list[int | None]] = {"answered": [], "abstained": []}
    for rec in (r for r in records if r.split == "train" and r.root_cause_category != "unknown"
                and r.subset in ("standard", "incomplete")):
        view = build_view(rec)
        out = diagnose_events(list(view.events), PipelineContext(model=model, line_counts=view.line_counts, gate=gate))
        ranked = [h.category.value for h in out.diagnosis.root_cause_hypotheses]
        state = "abstained" if out.diagnosis.abstain else "answered"
        by_state[state].append(pos(ranked, rec.root_cause_category))
    save(model.name, by_state, f"{model.name} {model.version} with its gate, train standard+incomplete faults")

    gen = ROOT / "evaluation" / "results" / "generations" / "ft-v0.1_validation.jsonl"
    if gen.exists():
        texts = {g["incident_id"]: g["text"] for g in map(json.loads, gen.read_text(encoding="utf-8").splitlines())}
        by_state = {"answered": [], "abstained": []}
        for rec in (r for r in records if r.split == "validation" and r.root_cause_category != "unknown"
                    and r.subset in ("standard", "incomplete")):
            parsed = parse_answer(texts.get(rec.incident_id, "")) or {"causes": [], "alternatives": [],
                                                                       "abstain": True}
            ranked = list(dict.fromkeys([c["category"] for c in parsed["causes"]] + parsed["alternatives"]))
            by_state["abstained" if parsed["abstain"] else "answered"].append(pos(ranked, rec.root_cause_category))
        save("failtrace-slm", by_state, "failtrace-slm v0.1 (causes then alternatives), validation faults")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
