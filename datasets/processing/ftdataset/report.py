"""Dataset statistics: class distribution per split and evidence statistics (actual counts only)."""

from __future__ import annotations

import hashlib
import statistics
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import Any

from ftdataset.schema import IncidentRecord


def dataset_fingerprint(records: Sequence[IncidentRecord]) -> str:
    h = hashlib.sha256()
    for r in sorted(records, key=lambda r: r.incident_id):
        h.update(r.model_dump_json().encode())
    return h.hexdigest()[:16]


def summarize(records: Sequence[IncidentRecord]) -> dict[str, Any]:
    by_split: dict[str, list[IncidentRecord]] = defaultdict(list)
    for r in records:
        by_split[r.split or "unassigned"].append(r)

    def stats(rs: Sequence[IncidentRecord]) -> dict[str, Any]:
        n_events = [len(r.events) for r in rs]
        return {
            "incidents": len(rs),
            "families": len({r.family_id for r in rs}),
            "systems": dict(sorted(Counter(r.system for r in rs).items())),
            "subsets": dict(sorted(Counter(r.subset for r in rs).items())),
            "format_variants": dict(sorted(Counter(r.format_variant for r in rs).items())),
            "categories": dict(sorted(Counter(r.root_cause_category for r in rs if r.subset == "standard").items())),
            "multi_fault_categories": dict(
                sorted(
                    Counter(
                        c
                        for r in rs
                        if r.subset == "multi_fault"
                        for c in [r.root_cause_category, *(a.category for a in r.additional_root_causes)]
                    ).items()
                )
            ),
            "incomplete_categories": dict(
                sorted(Counter(r.root_cause_category for r in rs if r.subset == "incomplete").items())
            ),
            "abstain_incidents": sum(r.abstain for r in rs),
            "events_per_incident": {
                "mean": round(statistics.mean(n_events), 1) if n_events else 0,
                "median": statistics.median(n_events) if n_events else 0,
                "min": min(n_events, default=0),
                "max": max(n_events, default=0),
            },
            "root_events_per_fault_incident": round(
                statistics.mean([len(r.supporting_evidence) for r in rs if not r.abstain] or [0]), 2
            ),
            "distractor_events": sum(e.gold_role == "distractor" for r in rs for e in r.events),
        }

    return {
        "fingerprint": dataset_fingerprint(records),
        "overall": stats(records),
        "splits": {k: stats(v) for k, v in sorted(by_split.items())},
    }


def markdown_table(summary: dict[str, Any]) -> str:
    splits = list(summary["splits"])
    cats = sorted({c for s in summary["splits"].values() for c in s["categories"]})
    lines = ["| Category | " + " | ".join(splits) + " |", "|---|" + "---:|" * len(splits)]
    for c in cats:
        lines.append(f"| {c} | " + " | ".join(str(summary["splits"][s]["categories"].get(c, 0)) for s in splits) + " |")
    for subset, label in (
        ("multi_fault", "*multi-fault incidents*"),
        ("incomplete", "*incomplete-evidence incidents*"),
        ("adversarial", "*adversarial incidents*"),
    ):
        lines.append(
            f"| {label} | " + " | ".join(str(summary["splits"][s]["subsets"].get(subset, 0)) for s in splits) + " |"
        )
    lines.append("| **Total** | " + " | ".join(str(summary["splits"][s]["incidents"]) for s in splits) + " |")
    return "\n".join(lines)
