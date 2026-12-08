"""Diagnostic Coverage report (roadmap 1.4): for each root-cause category, can the diagnosers we have
actually diagnose it, on seen systems (test) and on an unseen one (test_ood)?

    backend\\.venv\\Scripts\\python evaluation\\diagnostic_coverage.py

Reads the same stored, ungated blind-diagnosis results as collisions.py (one manifest: every source file
with its SHA-256), so every number links to an artifact. Standard single-fault incidents only; a gold
"abstain" (healthy) incident is its own row.

Per (split, category, diagnoser): correct / wrong / abstained counts, accuracy with a 95% Wilson
interval, and the most frequent wrong answer. Status rule, on the interval so small samples don't
overclaim:
* covered     the lower bound is at least 0.80;
* blind spot  the upper bound is below 0.50;
* partial     everything else.
Per (split, category) the best diagnoser is named, and a category is a *shared blind spot* when every
diagnoser is a blind spot on it.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime

from collisions import FINGERPRINT, RESULTS, ROOT, SOURCES, wilson

SPLITS = ("test", "test_ood")
COVERED_LOW = 0.80
BLIND_HIGH = 0.50


def status(ci: tuple[float, float]) -> str:
    return "covered" if ci[0] >= COVERED_LOW else "blind spot" if ci[1] < BLIND_HIGH else "partial"


def per_category(predictions: list[dict]) -> dict[str, dict]:
    """Coverage of each gold category for one diagnoser on one split."""
    by_gold: dict[str, Counter] = defaultdict(Counter)
    for p in predictions:
        if p["subset"] == "standard":
            by_gold[p["gold"]][p["predicted"]] += 1
    out = {}
    for gold, preds in sorted(by_gold.items()):
        n, k = sum(preds.values()), preds[gold]
        abstained = preds["abstain"] if gold != "abstain" else 0
        wrong = Counter({c: m for c, m in preds.items() if c not in (gold, "abstain")})
        ci = wilson(k, n)
        out[gold] = {"n": n, "correct": k, "wrong": sum(wrong.values()), "abstained": abstained,
                     "accuracy": round(k / n, 4), "ci95": ci, "status": status(ci),
                     "top_wrong": wrong.most_common(1)[0] if wrong else None}
    return out


def summarize(per_method: dict[str, dict[str, dict]]) -> dict[str, dict]:
    """Across diagnosers: the best one per category, and whether all of them are blind to it."""
    cats = sorted({c for rows in per_method.values() for c in rows})
    out = {}
    for c in cats:
        rows = {m: r[c] for m, r in per_method.items() if c in r}
        best = max(rows, key=lambda m: (rows[m]["accuracy"], m))
        out[c] = {"best": best, "best_accuracy": rows[best]["accuracy"], "best_status": rows[best]["status"],
                  "shared_blind_spot": all(r["status"] == "blind spot" for r in rows.values())}
    return out


def main() -> int:
    report = {"report": "diagnostic coverage per category (standard incidents, ungated diagnosers)",
              "dataset_fingerprint": FINGERPRINT, "status_rule": {"covered_ci_low": COVERED_LOW,
                                                                  "blind_spot_ci_high": BLIND_HIGH},
              "run_utc": datetime.now(UTC).isoformat(timespec="seconds"), "manifest": {}, "splits": {}}
    for split in SPLITS:
        per_method = {}
        for method, files in SOURCES.items():
            path = RESULTS / files[split]
            if not path.exists():
                continue
            report["manifest"][files[split]] = hashlib.sha256(path.read_bytes()).hexdigest()
            data = json.loads(path.read_text(encoding="utf-8"))
            per_method[method] = per_category(data["splits"][split]["predictions"])
        summary = summarize(per_method)
        report["splits"][split] = {"per_method": per_method, "summary": summary}
        print(f"[{split}] categories covered / partial / blind spot, per diagnoser:")
        for m, rows in per_method.items():
            n = Counter(r["status"] for r in rows.values())
            print(f"   {m:28s} {n['covered']:2d} / {n['partial']:2d} / {n['blind spot']:2d}")
        print(f"[{split}] category: best diagnoser (accuracy, status)")
        for c, s in summary.items():
            flag = "  <- shared blind spot" if s["shared_blind_spot"] else ""
            print(f"   {c:28s} {s['best']:28s} {s['best_accuracy']:.2f}  {s['best_status']}{flag}")
    out = RESULTS / f"coverage_{FINGERPRINT}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
