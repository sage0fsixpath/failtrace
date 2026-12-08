"""Failure Collision Engine, first slice: collisions measured from stored blind-diagnosis results.

    backend\\.venv\\Scripts\\python evaluation\\collisions.py

A *diagnostic collision* is a pair of distinct root causes that a diagnoser confuses on the evidence
it was given: P(predicted = B | true cause = A) is high. This script measures that from the
prediction files `evaluate_rca.py` / `evaluate_slm.py` already wrote, so every number links to an
artifact. Only one comparison method is implemented here: **empirical classifier confusion**. A
collision found by one diagnoser may just be that diagnoser's weakness; a pair confused by several
independent methods is stronger evidence that the logs themselves don't separate the causes.

Scope: standard single-fault incidents (gold is one cause). Abstentions are counted separately as
missed diagnoses, not as collisions. Healthy incidents are left out.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evaluation" / "results"
FINGERPRINT = "1a7f3d9783a8971f"
# (method, split) -> result file; ungated, so a confusion isn't hidden by a gate's abstention.
SOURCES = {
    "rule-based-baseline 0.2.0": {s: f"rca_rule-based-baseline_{FINGERPRINT}.json" for s in ("test", "test_ood")},
    "tfidf-logreg": {s: f"rca_tfidf-logreg_{FINGERPRINT}.json" for s in ("test", "test_ood")},
    "svd-hgboost": {s: f"rca_svd-hgboost_{FINGERPRINT}.json" for s in ("test", "test_ood")},
    "failtrace-slm v0.1": {s: f"rca_slm-ft-v0.1_{s}_{FINGERPRINT}.json" for s in ("test", "test_ood")},
}
MIN_RATE = 0.10  # report a pair when at least 10% of A is diagnosed as B ...
MIN_COUNT = 3  # ... and it happened at least 3 times


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for k successes out of n."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4))


def confusions(predictions: list[dict]) -> list[dict]:
    """Collision pairs A -> B from one method's predictions on one split."""
    rows = [p for p in predictions if p["subset"] == "standard" and p["gold"] != "abstain"]
    per_gold: dict[str, Counter] = defaultdict(Counter)
    for p in rows:
        per_gold[p["gold"]][p["predicted"]] += 1
    out = []
    for a, preds in sorted(per_gold.items()):
        n = sum(preds.values())
        for b, k in preds.items():
            if b in (a, "abstain") or k < MIN_COUNT or k / n < MIN_RATE:
                continue
            out.append({"cause": a, "confused_with": b, "count": k, "of": n, "rate": round(k / n, 4),
                        "ci95": wilson(k, n), "missed_rate": round(preds["abstain"] / n, 4)})
    return out


def groups(pairs: list[tuple[str, str]]) -> list[list[str]]:
    """Connected components of the collision graph: causes that blur into each other."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        parent[find(a)] = find(b)
    comps: dict[str, list[str]] = defaultdict(list)
    for x in parent:
        comps[find(x)].append(x)
    return sorted((sorted(c) for c in comps.values() if len(c) > 1), key=lambda c: (-len(c), c))


def main() -> int:
    report = {"method": "empirical classifier confusion (one of the FCE comparison methods; others not implemented)",
              "dataset_fingerprint": FINGERPRINT, "min_rate": MIN_RATE, "min_count": MIN_COUNT,
              "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "splits": {}}
    for split in ("test", "test_ood"):
        per_method, sources = {}, {}
        for method, files in SOURCES.items():
            path = RESULTS / files[split]
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            per_method[method] = confusions(data["splits"][split]["predictions"])
            sources[method] = files[split]
        # A pair is "shared" when several diagnosers make the same confusion.
        by_pair: dict[tuple[str, str], list[str]] = defaultdict(list)
        for method, pairs in per_method.items():
            for p in pairs:
                by_pair[(p["cause"], p["confused_with"])].append(method)
        shared = [{"cause": a, "confused_with": b, "methods": ms, "n_methods": len(ms)}
                  for (a, b), ms in sorted(by_pair.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
        report["splits"][split] = {"sources": sources, "per_method": per_method, "pairs_across_methods": shared,
                                   "collision_groups": groups(list(by_pair))}
        print(f"[{split}] collisions (rate >= {MIN_RATE:.0%}, count >= {MIN_COUNT}):")
        rate = {(m, p["cause"], p["confused_with"]): p["rate"] for m, ps in per_method.items() for p in ps}
        for s in shared:
            rates = ", ".join(f"{m}: {rate[(m, s['cause'], s['confused_with'])]:.0%}" for m in s["methods"])
            print(f"   {s['cause']} -> {s['confused_with']}  [{s['n_methods']} method(s): {rates}]")
        print(f"   groups: {report['splits'][split]['collision_groups']}")
    out = RESULTS / f"collisions_{FINGERPRINT}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
