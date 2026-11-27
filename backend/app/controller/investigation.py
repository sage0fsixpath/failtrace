"""Investigation runner: an explicit, persisted state machine.

Phase 2 runs the lightweight pipeline synchronously (the rule-based baseline takes milliseconds).
The same state transitions will be driven by the persistent worker once model inference,
MED, DTM and RCSI are added (Phase 9); every transition is committed so progress is observable.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.calibration.reliability import load_model as load_reliability
from app.calibration.reliability import workspace_risk_target
from app.controller.pipeline import PipelineContext, diagnose_events
from app.database.models import (
    CausalEdge,
    CausalNode,
    EdgeOrigin,
    EvidenceReference,
    Incident,
    Investigation,
    InvestigationState,
    LogEvent,
    ModelVersion,
    RootCauseHypothesis,
    UploadedFile,
    VerificationStatus,
    Workspace,
)
from app.evidence.selection import SelectionConfig
from app.inference.base import DiagnosticModel
from app.schemas.diagnosis import CausalGraph, InvestigationResult
from app.schemas.events import NormalizedEvent

logger = logging.getLogger("failtrace.investigation")

# Allowed transitions; anything else is a programming error.
_TRANSITIONS: dict[InvestigationState, set[InvestigationState]] = {
    InvestigationState.QUEUED: {
        InvestigationState.SELECTING_EVIDENCE,
        InvestigationState.CANCELLED,
        InvestigationState.FAILED,
    },
    InvestigationState.SELECTING_EVIDENCE: {
        InvestigationState.GENERATING_HYPOTHESES,
        InvestigationState.FAILED,
        InvestigationState.CANCELLED,
    },
    InvestigationState.GENERATING_HYPOTHESES: {
        InvestigationState.VERIFYING_EVIDENCE,
        InvestigationState.FAILED,
        InvestigationState.CANCELLED,
    },
    InvestigationState.VERIFYING_EVIDENCE: {
        InvestigationState.COMPLETED,
        InvestigationState.ABSTAINED,
        InvestigationState.FAILED,
    },
}
TERMINAL = {
    InvestigationState.COMPLETED,
    InvestigationState.ABSTAINED,
    InvestigationState.FAILED,
    InvestigationState.CANCELLED,
}


class InvalidTransition(RuntimeError):
    pass


def _advance(db: Session, inv: Investigation, new: InvestigationState) -> None:
    if new not in _TRANSITIONS.get(inv.state, set()):
        raise InvalidTransition(f"{inv.state} -> {new}")
    inv.state = new
    if new in TERMINAL:
        inv.finished_at = datetime.now(UTC)
    db.commit()


def load_incident_events(db: Session, incident: Incident) -> tuple[list[NormalizedEvent], dict[str, int]]:
    """Events as pure data. ``source_file`` is the file UUID so it is unique within the incident."""
    line_counts = {
        str(fid): n
        for fid, n in db.execute(
            select(UploadedFile.id, UploadedFile.line_count).where(UploadedFile.incident_id == incident.id)
        )
    }
    rows = db.scalars(select(LogEvent).where(LogEvent.incident_id == incident.id).order_by(LogEvent.event_key)).all()
    events = [
        NormalizedEvent(
            event_key=r.event_key,
            source_file=str(r.file_id),
            line_start=r.line_start,
            line_end=r.line_end,
            occurred_at=r.occurred_at,
            timestamp_raw=r.timestamp_raw,
            timezone_assumed=r.timezone_assumed,
            severity=r.severity,
            service=r.service,
            request_id=r.request_id,
            trace_id=r.trace_id,
            process_id=r.process_id,
            thread_id=r.thread_id,
            error_class=r.error_class,
            error_code=r.error_code,
            template_id=r.template_id,
            template=r.template,
            message=r.message,
            stack_trace=r.stack_trace,
            occurrence_count=r.occurrence_count,
            attributes=dict(r.attributes or {}),
        )
        for r in rows
    ]
    return events, line_counts


def _model_version(db: Session, model: DiagnosticModel) -> ModelVersion:
    mv = db.scalar(select(ModelVersion).where(ModelVersion.name == model.name, ModelVersion.version == model.version))
    if mv is None:
        mv = ModelVersion(
            name=model.name,
            version=model.version,
            backend="rule_based" if model.is_baseline else "model",
            license="Apache-2.0" if model.is_baseline else None,
        )
        db.add(mv)
        db.flush()
    return mv


def fail_interrupted(db: Session) -> int:
    """Mark investigations left non-terminal by a process restart as failed. Returns how many."""
    rows = db.scalars(select(Investigation).where(Investigation.state.not_in(TERMINAL))).all()
    for inv in rows:
        inv.state = InvestigationState.FAILED
        inv.error = "Interrupted: the API process restarted before this investigation finished. Run it again."
        inv.finished_at = datetime.now(UTC)
    db.commit()
    return len(rows)


def create_investigation(
    db: Session, incident: Incident, model: DiagnosticModel, *, idempotency_key: str | None = None,
    mode: str = "basic",
) -> Investigation:
    """Persist a QUEUED investigation. ``execute_investigation`` runs it (inline or in the background)."""
    inv = Investigation(
        incident_id=incident.id,
        state=InvestigationState.QUEUED,
        mode=mode,
        idempotency_key=idempotency_key,
        model_version_id=_model_version(db, model).id,
    )
    db.add(inv)
    db.commit()
    return inv


def run_investigation(
    db: Session,
    incident: Incident,
    model: DiagnosticModel,
    *,
    idempotency_key: str | None = None,
    selection_config: SelectionConfig | None = None,
) -> Investigation:
    inv = create_investigation(db, incident, model, idempotency_key=idempotency_key)
    return execute_investigation(db, inv, incident, model, selection_config=selection_config)


def _filenames(db: Session, incident: Incident) -> dict[str, int]:
    """Original filename -> line count, as the model was trained to see them."""
    return {name: n for name, n in db.execute(
        select(UploadedFile.original_filename, UploadedFile.line_count).where(UploadedFile.incident_id == incident.id)
    )}


def incident_context(db: Session, incident: Incident, model: DiagnosticModel,
                     selection_config: SelectionConfig | None = None) -> tuple[list[NormalizedEvent], PipelineContext]:
    """All events of an incident plus everything the pipeline needs to diagnose them."""
    events, line_counts = load_incident_events(db, incident)
    workspace = db.get(Workspace, incident.workspace_id)
    ctx = PipelineContext(
        model=model, line_counts=line_counts, file_line_counts=_filenames(db, incident),
        environment=dict(incident.environment or {}), title=incident.title,
        gate=load_reliability(model.name),
        risk_target=workspace_risk_target(workspace.settings if workspace else None),
        selection_config=selection_config,
    )
    return events, ctx


def execute_investigation(
    db: Session,
    inv: Investigation,
    incident: Incident,
    model: DiagnosticModel,
    *,
    selection_config: SelectionConfig | None = None,
) -> Investigation:
    inv.started_at = datetime.now(UTC)
    db.commit()
    started = time.perf_counter()
    try:
        events, ctx = incident_context(db, incident, model, selection_config)
        # Reliability gate (spec section 20): a diagnosis whose estimated reliability is below the
        # threshold calibrated for this backend at the workspace's risk target is withheld.
        out = diagnose_events(events, ctx, on_stage=lambda s: _advance(db, inv, InvestigationState(s)))
        inv.model_calls += 1
        if out.assessment is not None:
            inv.reliability = out.assessment.probability

        result = InvestigationResult(
            backend=model.name,
            model_version=model.version,
            is_baseline=model.is_baseline,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            selection=out.selection,
            diagnosis=out.diagnosis,
            verification=out.verification,
            graph=out.graph,
            reliability=out.assessment,
        )
        inv.result = result.model_dump(mode="json")
        inv.abstained = out.diagnosis.abstain
        _persist_hypotheses(db, inv, result, incident)
        _persist_graph(db, inv, out.graph, incident)
        _advance(db, inv, InvestigationState.ABSTAINED if out.diagnosis.abstain else InvestigationState.COMPLETED)
    except Exception as exc:  # recorded on the row; the API reports a failed investigation
        db.rollback()
        logger.exception("investigation failed", extra={"investigation_id": str(inv.id)})
        inv = db.get(Investigation, inv.id) or inv
        inv.error = f"{type(exc).__name__}: {exc}"[:2000]
        inv.state = InvestigationState.FAILED
        inv.finished_at = datetime.now(UTC)
        db.commit()
    return inv


def _persist_graph(db: Session, inv: Investigation, graph: CausalGraph, incident: Incident) -> None:
    event_ids = dict(
        db.execute(select(LogEvent.event_key, LogEvent.id).where(LogEvent.incident_id == incident.id)).all()
    )
    node_rows: dict[str, CausalNode] = {}
    for n in graph.nodes:
        row = CausalNode(
            investigation_id=inv.id, node_key=n.id, kind=n.kind, label=n.label[:300],
            event_id=event_ids.get(n.event_key) if n.event_key else None,
            attributes={"layer": n.layer, "row": n.row, "primary": n.primary, "service": n.service,
                        "severity": n.severity, "category": n.category.value if n.category else None},
        )
        db.add(row)
        node_rows[n.id] = row
    db.flush()
    for e in graph.edges:
        db.add(CausalEdge(
            investigation_id=inv.id, source_id=node_rows[e.source].id, target_id=node_rows[e.target].id,
            relationship_type=e.relationship, origin=EdgeOrigin(e.origin),
            evidence_event_keys=e.evidence_ids, contradicted=e.contradicted,
        ))


def _persist_hypotheses(db: Session, inv: Investigation, result: InvestigationResult, incident: Incident) -> None:
    event_ids = dict(
        db.execute(select(LogEvent.event_key, LogEvent.id).where(LogEvent.incident_id == incident.id)).all()
    )
    statuses = {h.category: h.status for h in result.verification.hypotheses}
    for rank, h in enumerate(result.diagnosis.root_cause_hypotheses, start=1):
        row = RootCauseHypothesis(
            investigation_id=inv.id,
            rank=rank,
            category=h.category.value,
            explanation=h.explanation,
            score=h.score,
            is_calibrated=h.calibrated,
            affected_services=h.affected_services,
            missing_evidence=h.missing_information,
            verification_requirements=h.verification_requirements,
            verification_status=VerificationStatus(statuses.get(h.category, "unverified")),
        )
        db.add(row)
        db.flush()
        for role, keys in (("supporting", h.supporting_evidence_ids), ("contradicting", h.contradictory_evidence_ids)):
            for key in keys:
                db.add(
                    EvidenceReference(
                        hypothesis_id=row.id,
                        event_id=event_ids[key],
                        role=role,
                        status=VerificationStatus.REFERENCE_VALID,
                    )
                )
