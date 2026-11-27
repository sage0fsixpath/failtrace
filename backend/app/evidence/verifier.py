"""Deterministic evidence verifier, independent of the model that produced the diagnosis.

Checks performed (spec section 22): event identifier existence, source line validity, temporal
consistency of causal edges, contradictory evidence, and causal/remediation claims without
evidence. References to nonexistent events are removed, never accepted.

A valid citation is not proof: this layer establishes ``reference_valid`` at best. Semantic support
classification is a separate, not-yet-implemented component, reported as ``not_performed``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.events.untrusted import is_injection_suspected
from app.schemas.diagnosis import (
    CausalEdgeClaim,
    DiagnosisOutput,
    HypothesisVerification,
    VerificationIssue,
    VerificationReport,
)
from app.schemas.events import NormalizedEvent

TEMPORAL_TOLERANCE_S = 1.0  # clock jitter allowed between sources


def _edge_temporal_issue(edge: CausalEdgeClaim, events: Mapping[str, NormalizedEvent]) -> VerificationIssue | None:
    src, dst = events[edge.source], events[edge.target]
    if not (src.occurred_at and dst.occurred_at):
        return None
    lag = (src.occurred_at - dst.occurred_at).total_seconds()
    if lag <= TEMPORAL_TOLERANCE_S:
        return None
    cross_source_uncertain = src.source_file != dst.source_file and (src.timezone_assumed or dst.timezone_assumed)
    return VerificationIssue(
        severity="warning" if cross_source_uncertain else "error",
        code="effect_precedes_cause",
        message=(
            f"{edge.source} is {lag:.1f}s after {edge.target} but is claimed to {edge.relationship} it"
            + (" (timezones assumed across files; ordering uncertain)" if cross_source_uncertain else "")
        ),
        evidence_ids=[edge.source, edge.target],
    )


def verify_diagnosis(
    output: DiagnosisOutput,
    events: Sequence[NormalizedEvent],
    file_line_counts: Mapping[str, int],
) -> tuple[DiagnosisOutput, VerificationReport]:
    """Return a sanitised copy of ``output`` and a report of every check."""
    by_key = {e.event_key: e for e in events}
    issues: list[VerificationIssue] = []
    removed: set[str] = set()

    # Line validity of every known event (guards against stale/corrupt event rows).
    bad_lines = {
        e.event_key
        for e in events
        if e.source_file in file_line_counts
        and (e.line_start < 1 or e.line_end > file_line_counts[e.source_file] or e.line_end < e.line_start)
    }
    if bad_lines:
        issues.append(
            VerificationIssue(
                severity="error",
                code="invalid_line_reference",
                message="Events point outside their source file",
                evidence_ids=sorted(bad_lines),
            )
        )

    def keep(keys: Sequence[str]) -> list[str]:
        valid = []
        for k in keys:
            if k in by_key and k not in bad_lines:
                valid.append(k)
            else:
                removed.add(k)
        return list(dict.fromkeys(valid))

    # Events whose text is instruction-like user input can never *support* a hypothesis, whichever
    # backend cited them (a model may have been persuaded by the very text it cites).
    suspected = {e.event_key for e in events if is_injection_suspected(e)}
    untrusted_dropped: set[str] = set()

    def supporting(keys: Sequence[str]) -> list[str]:
        valid = keep(keys)
        untrusted_dropped.update(k for k in valid if k in suspected)
        return [k for k in valid if k not in suspected]

    out = output.model_copy(deep=True)
    out.supporting_evidence_ids = supporting(out.supporting_evidence_ids)
    out.contradictory_evidence_ids = keep(out.contradictory_evidence_ids)

    hyp_reports: list[HypothesisVerification] = []
    for h in out.root_cause_hypotheses:
        h.supporting_evidence_ids = supporting(h.supporting_evidence_ids)
        h.contradictory_evidence_ids = keep(h.contradictory_evidence_ids)
        n_sup, n_con = len(h.supporting_evidence_ids), len(h.contradictory_evidence_ids)
        if n_sup == 0:
            status = "insufficient_evidence"
        elif n_con >= n_sup:
            status = "contradicted"
        elif n_con:
            status = "partially_supported"
        else:
            status = "reference_valid"
        hyp_reports.append(
            HypothesisVerification(category=h.category, status=status, valid_supporting=n_sup, contradicting=n_con)
        )

    chain: list[CausalEdgeClaim] = []
    for edge in out.failure_chain:
        if edge.source in suspected or edge.target in suspected:
            untrusted_dropped.update(k for k in (edge.source, edge.target) if k in suspected)
            continue  # no causal claim may rest on injected text
        if edge.source not in by_key or edge.target not in by_key:
            removed.update(k for k in (edge.source, edge.target) if k not in by_key)
            issues.append(
                VerificationIssue(
                    severity="error",
                    code="edge_unknown_event",
                    message=f"Edge {edge.source}->{edge.target} cites an unknown event",
                    evidence_ids=[edge.source, edge.target],
                )
            )
            continue
        edge.evidence_ids = keep(edge.evidence_ids)
        if edge.origin == "inferred" and not edge.evidence_ids:
            issues.append(
                VerificationIssue(
                    severity="error",
                    code="unsupported_causal_claim",
                    message=f"Inferred edge {edge.source}->{edge.target} has no evidence",
                    evidence_ids=[edge.source, edge.target],
                )
            )
            continue
        if edge.relationship in ("causes", "precedes", "propagates_to"):
            temporal = _edge_temporal_issue(edge, by_key)
            if temporal:
                issues.append(temporal)
                if temporal.severity == "error":
                    continue  # drop edges whose effect clearly precedes the cause
        chain.append(edge)
    out.failure_chain = chain

    if untrusted_dropped:
        issues.append(
            VerificationIssue(
                severity="warning",
                code="untrusted_evidence",
                message="Instruction-like user-supplied text was cited as evidence; it cannot support a diagnosis",
                evidence_ids=sorted(untrusted_dropped),
            )
        )

    if removed:
        issues.append(
            VerificationIssue(
                severity="error",
                code="nonexistent_reference",
                message="References to events that do not exist were removed",
                evidence_ids=sorted(removed),
            )
        )

    top_unsupported = bool(hyp_reports) and hyp_reports[0].status in ("insufficient_evidence", "contradicted")
    if out.recommended_fixes and (out.abstain or top_unsupported):
        issues.append(
            VerificationIssue(
                severity="warning",
                code="unsupported_remediation",
                message="Remediation withheld because the top hypothesis is not supported",
            )
        )
        out.recommended_fixes = []

    forced = not out.abstain and (not out.root_cause_hypotheses or top_unsupported)
    if forced:
        out.abstain = True
        out.uncertainty_level = "high"
        out.failure_chain = []
        out.limitations = [
            *out.limitations,
            "Verifier forced abstention: the top hypothesis lacks valid, uncontradicted evidence.",
        ]

    return out, VerificationReport(
        hypotheses=hyp_reports, issues=issues, removed_references=sorted(removed), forced_abstain=forced
    )
