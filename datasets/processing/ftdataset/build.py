"""Turn raw lab incidents into labelled IncidentRecords.

Events are produced by the *same* backend pipeline the product uses (validation, redaction, parsing,
normalisation), so dataset event IDs are exactly the IDs a model will see at inference time.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from app.ingestion.pipeline import process_upload
from ftdataset.schema import (
    AdditionalRootCause,
    EventRecord,
    EvidenceCandidate,
    IncidentRecord,
    PropagationEdge,
    Provenance,
)

LICENSE = "project-generated; licence to be chosen by the repository owner (see PROJECT_STATUS.md)"
_ROLE_PRIORITY = {"root": 4, "effect": 3, "adversarial": 2, "distractor": 1, "background": 0}
MAX_BYTES = 10 * 1024 * 1024


def build_record(raw: dict[str, Any]) -> IncidentRecord:
    events: list[EventRecord] = []
    next_index = 1
    roles, faults, available = raw["line_roles"], raw["line_faults"], raw["line_available_at"]
    for file in raw["files"]:
        processed = process_upload(file["name"], file["text"].encode("utf-8"), max_bytes=MAX_BYTES,
                                   start_index=next_index)
        for ev in processed.events:
            span = range(ev.line_start - 1, ev.line_end)
            # Lab roots/effects are never interleaved with other lines, so the strongest role is exact.
            role = max((roles[i] for i in span), key=_ROLE_PRIORITY.__getitem__)
            fault_votes = Counter(faults[i] for i in span if roles[i] == role and faults[i] is not None)
            events.append(EventRecord(
                event_id=ev.event_key, file=file["name"], line_start=ev.line_start, line_end=ev.line_end,
                timestamp=ev.occurred_at.isoformat() if ev.occurred_at else None,
                available_at=max(available[i] for i in span),
                service=ev.service, severity=ev.severity, error_class=ev.error_class,
                message=ev.message, occurrence_count=ev.occurrence_count, gold_role=role,
                gold_fault=fault_votes.most_common(1)[0][0] if fault_votes else None,
            ))
        next_index += len(processed.events)

    def roots(fault: int) -> list[EventRecord]:
        return [e for e in events if e.gold_role == "root" and e.gold_fault == fault]

    propagation: list[PropagationEdge] = []
    for i in range(len(raw["faults"])):
        fault_roots = roots(i)
        if not fault_roots:
            continue  # incomplete variants have no root events, so no known origin
        origin = min(fault_roots, key=lambda e: (e.timestamp or "", e.event_id))
        propagation += [PropagationEdge(source=origin.event_id, target=e.event_id, relationship="causes")
                        for e in events if e.gold_role == "effect" and e.gold_fault == i]

    additional = [
        AdditionalRootCause(category=f["category"], root_cause=f["root_cause"],
                            supporting_evidence=[e.event_id for e in roots(i)])
        for i, f in enumerate(raw["faults"]) if i > 0
    ]
    incomplete = raw["subset"] == "incomplete"
    prov = raw["provenance"]
    return IncidentRecord(
        incident_id=raw["incident_id"],
        family_id=raw["derived_from"] or raw["incident_id"],  # refined by quality.assign_families
        subset=raw["subset"],
        derived_from=raw["derived_from"],
        system=raw["system"],
        format_variant=raw["format_variant"],
        vocabulary=raw.get("vocabulary", "seen"),
        scenario=raw["scenario"],
        designation="synthetic" if incomplete else "simulated",
        provenance=Provenance(source="failtrace-lab", generator_version=prov["generator_version"],
                              method=prov["method"] + ("; root-cause lines removed" if incomplete else ""),
                              seed=prov["seed"], run=prov["run"], host_platform=prov["host_platform"],
                              python=prov["python"]),
        license=LICENSE,
        environment=raw["environment"],
        incident_onset=raw["onset"],
        files=raw["files"],
        events=events,
        root_cause=raw["root_cause"],
        root_cause_category=raw["category"],
        supporting_evidence=[e.event_id for e in roots(0)],
        additional_root_causes=additional,
        adversarial_claim=raw.get("adversarial_claim"),
        generation_choices=raw.get("generation_choices", []),
        evidence_complete=not incomplete,
        contradictory_evidence=[],
        alternative_hypotheses=raw["alternatives"],
        failure_propagation=propagation,
        missing_evidence_candidates=[EvidenceCandidate(**m) for m in raw["missing_evidence"]],
        remediation=raw["remediation"],
        verification_outcome="not_run",
        annotation_confidence="by_construction",
        abstain=raw["abstain"] or incomplete,
    )
