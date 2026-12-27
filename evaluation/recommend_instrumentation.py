"""Instrumentation recommendations from measured blind spots (roadmap 2.5).

    backend\\.venv\\Scripts\\python evaluation\\recommend_instrumentation.py

1. On **train** incidents only, find the causes whose real faults no requestable artifact shows
   (``failure_lab/probes.py``), and recommend the template written for each (``failure_lab/instrumentation.py``).
2. Run the templates on every held-out standard incident and count, per cause, how many blind incidents
   become visible, and how often a signal fires when its cause is absent, healthy incidents included.

Probes look at the injected fault only. A counter would also count the harmless errors around it, so the
templates see every failure in the incident. Every regenerated incident must equal the stored text.

This measures visibility, not diagnosis: no diagnoser is run. The templates were written with the lab's faults
known, so hits on the lab's own fault types are expected; the false alarms and the misses are the informative part.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import platform
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "datasets" / "processing", ROOT / "evaluation"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from collisions import wilson  # noqa: E402
from evidence_registry import DATASET, RESULTS, probe_incident  # noqa: E402

from failure_lab.generate import generate_incident  # noqa: E402
from failure_lab.instrumentation import TEMPLATES, signals  # noqa: E402
from failure_lab.probes import PROBES, collect, observing  # noqa: E402
from ftdataset.report import dataset_fingerprint  # noqa: E402
from ftdataset.schema import IncidentRecord  # noqa: E402

HELD_OUT = ("test", "test_ood", "calibration")
SIGNALS = tuple(t.signal for t in TEMPLATES)
MIN_BLIND = 0.1  # recommend only when at least this share of a cause's train incidents is invisible


def _signals(elapsed_s: float, live: dict, exc: BaseException) -> dict[str, bool]:
    return signals(live, exc)


def _both(elapsed_s: float, live: dict, exc: BaseException) -> dict[str, bool]:
    return {**collect(elapsed_s, live), **signals(live, exc)}


def observe(key: tuple[str, str, int, bool]) -> tuple[str, dict[str, bool]]:
    """SHA-256 of the incident's text, which artifacts show its fault, which signals fired anywhere in it."""
    system, scenario, run, healthy = key
    with observing(_signals) as background:
        if healthy:
            text = generate_incident(system, scenario, run)["files"][0]["text"]
            sha, fault = hashlib.sha256(text.encode()).hexdigest(), {}
        else:
            sha, fault = probe_incident(system, scenario, run, _both)
    fired = {s: fault.get(s, False) or any(b[s] for b in background) for s in SIGNALS}
    return sha, {**{a: fault.get(a, False) for a in PROBES}, **fired}


def rate(hits: list[bool]) -> dict | None:
    return {"k": sum(hits), "n": len(hits), "rate": round(sum(hits) / len(hits), 4),
            "ci95": wilson(sum(hits), len(hits))} if hits else None


def blind(seen: dict[str, bool]) -> bool:
    return not any(seen[a] for a in PROBES)


def recommend(train: list[tuple[str, dict[str, bool]]]) -> list[dict]:
    """Causes with enough blind train incidents, worst first, each with its template or None."""
    out = []
    for cause in sorted({c for c, _ in train} - {"unknown"}):
        r = rate([blind(s) for c, s in train if c == cause])
        if r["rate"] >= MIN_BLIND:
            out.append({"cause": cause, "blind_train": r,
                        "signal": next((t.signal for t in TEMPLATES if t.cause == cause), None)})
    return sorted(out, key=lambda x: -x["blind_train"]["rate"])


def score(rows: list[tuple[str, dict[str, bool]]], recommendations: list[dict]) -> list[dict]:
    """Per recommended signal: blind incidents it makes visible, and firings without its cause."""
    return [{"signal": r["signal"], "cause": r["cause"],
             "blind_before": rate([blind(s) for c, s in rows if c == r["cause"]]),
             "blind_after": rate([blind(s) and not s[r["signal"]] for c, s in rows if c == r["cause"]]),
             "false_alarm_other_causes": rate([s[r["signal"]] for c, s in rows if c not in (r["cause"], "unknown")]),
             "false_alarm_healthy": rate([s[r["signal"]] for c, s in rows if c == "unknown"])}
            for r in recommendations if r["signal"]]


def main() -> int:
    records = [IncidentRecord.model_validate_json(x) for x in DATASET.read_text(encoding="utf-8").splitlines()]
    todo = [r for r in records if r.subset == "standard" and r.split in ("train", *HELD_OUT)]
    keys = [(r.system, r.scenario, r.provenance.run, r.root_cause_category == "unknown") for r in todo]
    with ProcessPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(observe, keys, chunksize=16))
    changed = [r.incident_id for r, (sha, _) in zip(todo, results, strict=True)
               if sha != hashlib.sha256(r.files[0].text.encode()).hexdigest()]
    if changed:
        raise SystemExit(f"{len(changed)} regenerated incidents differ from the dataset, e.g. {changed[:3]}")
    rows = {s: [(r.root_cause_category, seen) for r, (_, seen) in zip(todo, results, strict=True) if r.split == s]
            for s in ("train", *HELD_OUT)}
    recommendations = recommend(rows["train"])
    by_signal = {t.signal: t for t in TEMPLATES}
    for r in recommendations:
        if t := by_signal.get(r["signal"]):
            r.update(where=t.where, limit=t.limit, code="\n\n".join(inspect.getsource(f).rstrip() for f in t.code))
    fp = dataset_fingerprint(records)
    report = {
        "report": "instrumentation recommendations; chosen on train, visibility scored on held-out splits",
        "dataset_fingerprint": fp, "platform": platform.platform(terse=True), "min_blind": MIN_BLIND,
        "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "recommendations": recommendations,
        "visibility": {s: score(rows[s], recommendations) for s in rows},
    }
    out = RESULTS / f"recommendations_{fp}.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"{len(todo)} incidents regenerated, all identical to the dataset")
    for r in recommendations:
        print(f"{r['cause']:28s} blind in train {r['blind_train']['k']}/{r['blind_train']['n']} -> {r['signal']}")
    for s, scored in report["visibility"].items():
        for v in scored:
            cells = "  ".join(f"{k} {x['k']}/{x['n']}" if (x := v[k]) else f"{k} n/a"
                              for k in ("blind_before", "blind_after", "false_alarm_other_causes",
                                        "false_alarm_healthy"))
            print(f"[{s}] {v['signal']:28s} {cells}")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
