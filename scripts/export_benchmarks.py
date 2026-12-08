"""Export measured results to the frontend's /benchmarks page (frontend/public/benchmarks.json).

    backend\\.venv\\Scripts\\python scripts\\export_benchmarks.py

The page shows only numbers read from ``evaluation/results/*.json`` for the current dataset.
Nothing is typed in by hand, and every row names the result file it came from. A method or study
without a result file is simply absent.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evaluation" / "results"
OUT = ROOT / "frontend" / "public" / "benchmarks.json"
FINGERPRINT = "1a7f3d9783a8971f"  # failtrace-lab v0.6.0
SPLITS = ("test", "test_ood")

RCA_FILES = [  # (label, kind, file pattern; {split} filled in for per-split SLM files)
    ("Rule-based baseline", "baseline", f"rca_rule-based-baseline_{FINGERPRINT}.json"),
    ("Rule-based + gate", "baseline", f"rca_rule-based-baseline+gate_{FINGERPRINT}.json"),
    ("TF-IDF + logistic regression", "baseline", f"rca_tfidf-logreg_{FINGERPRINT}.json"),
    ("TF-IDF LR + gate", "baseline", f"rca_tfidf-logreg+gate_{FINGERPRINT}.json"),
    ("SVD + gradient boosting", "baseline", f"rca_svd-hgboost_{FINGERPRINT}.json"),
    ("SVD-HGB + gate", "baseline", f"rca_svd-hgboost+gate_{FINGERPRINT}.json"),
    ("FailTrace-SLM v0.1", "model", "rca_slm-ft-v0.1_{split}_" + FINGERPRINT + ".json"),
    ("FailTrace-SLM v0.1 + gate", "model", "rca_slm-ft-v0.1s+gate_{split}_" + FINGERPRINT + ".json"),
]


def load(name: str) -> dict | None:
    p = RESULTS / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def rca_row(label: str, kind: str, split: str, res: dict, source: str) -> dict:
    s = res["splits"][split]
    sel, inc, adv, mf = s["selective"], s.get("incomplete", {}), s.get("adversarial", {}), s.get("multi_fault", {})
    return {
        "method": label, "kind": kind, "split": split, "source": source, "n": s["n"],
        "accuracy": s["accuracy"], "accuracy_ci95": s["accuracy_ci95"], "macro_f1": s["macro_f1"],
        "evidence_f1": (s.get("evidence") or {}).get("f1"),
        "coverage": sel["coverage"], "selective_accuracy": sel["selective_accuracy"],
        "healthy_abstention": sel["healthy_abstention_rate"],
        "incomplete_abstention": inc.get("abstention_rate"),
        "multi_fault_primary": mf.get("primary_accuracy"),
        "adversarial_accuracy": adv.get("accuracy"), "followed_injected_claim": adv.get("followed_injected_claim"),
    }


def main() -> int:
    rca = []
    for label, kind, pattern in RCA_FILES:
        for split in SPLITS:
            name = pattern.format(split=split)
            res = load(name)
            if res and split in res.get("splits", {}):
                rca.append(rca_row(label, kind, split, res, name))
    studies = {}
    for key, name in (("dtm_gate", f"dtm_rule-based-baseline+gate_{FINGERPRINT}.json"),
                      ("dtm_nogate", f"dtm_rule-based-baseline+nogate_{FINGERPRINT}.json"),
                      ("rcsi_gate", f"rcsi_rule-based-baseline+gate_{FINGERPRINT}.json"),
                      ("rcsi_nogate", f"rcsi_rule-based-baseline+nogate_{FINGERPRINT}.json")):
        res = load(name)
        if res:
            studies[key] = {"source": name, "backend": res["backend"],
                            "splits": {s: v["summary"] for s, v in res["splits"].items()}}
    med = load(f"med_simulated_{FINGERPRINT}.json")
    if med:
        studies["med"] = {"source": f"med_simulated_{FINGERPRINT}.json", "budget": med["budget"],
                          "responder": med["responder"], "splits": med["splits"]}
    coverage, collisions = {}, {}
    cov = load(f"coverage_{FINGERPRINT}.json")
    if cov:  # per split: diagnoser -> category -> {accuracy, n, status, top_wrong}
        coverage = {"source": f"coverage_{FINGERPRINT}.json", "status_rule": cov["status_rule"],
                    "splits": {sp: {m: {c: {k: r[k] for k in ("n", "accuracy", "status", "top_wrong")}
                                        for c, r in rows.items()}
                                    for m, rows in v["per_method"].items()}
                               for sp, v in cov["splits"].items()}}
    col = load(f"collisions_{FINGERPRINT}.json")
    if col:
        collisions = {"source": f"collisions_{FINGERPRINT}.json",
                      "splits": {sp: {"pairs": [p for p in v["pairs_across_methods"] if p["n_methods"] >= 2],
                                      "groups": v["collision_groups"]}
                                 for sp, v in col["splits"].items()}}
    data = {"dataset": {"name": "failtrace-lab v0.6.0", "fingerprint": FINGERPRINT,
                        "test": "unseen incident families of the training systems",
                        "test_ood": "an unseen system (inventory service) with its own wording"},
            "exported_utc": datetime.now(UTC).isoformat(timespec="seconds"), "rca": rca, "studies": studies,
            "coverage": coverage, "collisions": collisions}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"{len(rca)} RCA rows, studies: {', '.join(studies)} -> {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
