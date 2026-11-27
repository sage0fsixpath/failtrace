from __future__ import annotations

import uuid
from datetime import datetime
from functools import partial
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from app.api.audit import record_audit
from app.auth.deps import AppSettings, CurrentUser, DbSession, load_incident
from app.causal_graph.builder import to_graphml
from app.causal_graph.failure_map import build_failure_map
from app.controller.investigation import (
    TERMINAL,
    create_investigation,
    execute_investigation,
    load_incident_events,
    run_investigation,
)
from app.controller.studies import MODE_REPLAY, MODE_STRESS, execute_replay, execute_stress
from app.database.models import Incident, Investigation, InvestigationState, LogEvent, UploadedFile
from app.database.session import get_sessionmaker
from app.inference.registry import BackendUnavailable, get_diagnoser
from app.rcsi.transforms import EXTENDED, LIGHTWEIGHT
from app.schemas.diagnosis import CATEGORY_LABELS, CausalGraph, DiagnosisOutput

router = APIRouter(prefix="/incidents", tags=["investigations"])


class InvestigationOut(BaseModel):
    id: uuid.UUID
    incident_id: uuid.UUID
    state: str
    abstained: bool
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    result: dict[str, Any] | None


def _out(inv: Investigation) -> InvestigationOut:
    return InvestigationOut(id=inv.id, incident_id=inv.incident_id, state=inv.state.value, abstained=inv.abstained,
                            error=inv.error, started_at=inv.started_at, finished_at=inv.finished_at, result=inv.result)


def _latest(db: DbSession, incident_id: uuid.UUID, mode: str = "basic") -> Investigation | None:
    return db.scalar(select(Investigation).where(Investigation.incident_id == incident_id, Investigation.mode == mode)
                     .order_by(Investigation.created_at.desc()).limit(1))


@router.post("/{incident_id}/investigate", response_model=InvestigationOut, status_code=201)
def investigate(
    incident_id: uuid.UUID,
    request: Request,
    response: Response,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
    background: BackgroundTasks,
    idempotency_key: Annotated[str | None, Header(max_length=100)] = None,
):
    incident = load_incident(db, user, incident_id, write=True)
    scoped_key = f"{incident.id}:{idempotency_key}" if idempotency_key else None
    if scoped_key and (existing := db.scalar(select(Investigation).where(Investigation.idempotency_key == scoped_key))):
        response.status_code = 200
        return _out(existing)
    if db.scalar(select(LogEvent.id).where(LogEvent.incident_id == incident.id).limit(1)) is None:
        raise HTTPException(409, "Upload log evidence before starting an investigation")
    try:
        model = get_diagnoser(settings)
    except BackendUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc

    if model.is_baseline:  # milliseconds: run inline, return the finished investigation
        inv = run_investigation(db, incident, model, idempotency_key=scoped_key)
    else:  # model inference takes seconds: return QUEUED now, run in the background, client polls /status
        inv = create_investigation(db, incident, model, idempotency_key=scoped_key)
        background.add_task(_run_in_background, inv.id, incident.id, model)
        response.status_code = 202
    record_audit(db, request, "investigation.run", user_id=user.id, workspace_id=incident.workspace_id,
                 resource_type="investigation", resource_id=inv.id,
                 details={"state": inv.state.value, "backend": model.name, "version": model.version})
    db.commit()
    return _out(inv)


def _run_in_background(investigation_id: uuid.UUID, incident_id: uuid.UUID, model, runner=None) -> None:
    """Runs after the response is sent, with its own database session."""
    with get_sessionmaker()() as db:
        inv, incident = db.get(Investigation, investigation_id), db.get(Incident, incident_id)
        if inv is None or incident is None or inv.state != InvestigationState.QUEUED:
            return  # deleted or already handled
        (runner or execute_investigation)(db, inv, incident, model)


def _start_study(mode: str, runner, incident_id: uuid.UUID, request: Request, response: Response, user, db,
                 settings, background: BackgroundTasks) -> InvestigationOut:
    """Start a DTM replay or RCSI stress test: inline for the fast baseline, in the background otherwise."""
    incident = load_incident(db, user, incident_id, write=True)
    if db.scalar(select(LogEvent.id).where(LogEvent.incident_id == incident.id).limit(1)) is None:
        raise HTTPException(409, "Upload log evidence first")
    running = _latest(db, incident.id, mode)
    if running is not None and running.state not in TERMINAL:
        raise HTTPException(409, f"A {mode} is already running for this incident")
    try:
        model = get_diagnoser(settings)
    except BackendUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    inv = create_investigation(db, incident, model, mode=mode)
    if model.is_baseline:
        inv = runner(db, inv, incident, model)
    else:
        background.add_task(_run_in_background, inv.id, incident.id, model, runner)
        response.status_code = 202
    record_audit(db, request, f"investigation.{mode}", user_id=user.id, workspace_id=incident.workspace_id,
                 resource_type="investigation", resource_id=inv.id,
                 details={"state": inv.state.value, "backend": model.name, "version": model.version})
    db.commit()
    return _out(inv)


@router.post("/{incident_id}/replay", response_model=InvestigationOut, status_code=201)
def start_replay(incident_id: uuid.UUID, request: Request, response: Response, user: CurrentUser, db: DbSession,
                 settings: AppSettings, background: BackgroundTasks):
    """FailTrace-DTM: re-diagnose the incident at each point where new evidence became available."""
    return _start_study(MODE_REPLAY, execute_replay, incident_id, request, response, user, db, settings, background)


@router.post("/{incident_id}/stress", response_model=InvestigationOut, status_code=201)
def start_stress_test(incident_id: uuid.UUID, request: Request, response: Response, user: CurrentUser,
                      db: DbSession, settings: AppSettings, background: BackgroundTasks,
                      extended: bool = False):
    """FailTrace-RCSI: re-diagnose under label-preserving transformations (3 by default, all with extended)."""
    runner = partial(execute_stress, transformations=EXTENDED if extended else LIGHTWEIGHT)
    return _start_study(MODE_STRESS, runner, incident_id, request, response, user, db, settings, background)


@router.get("/{incident_id}/stress", response_model=InvestigationOut)
def latest_stress_test(incident_id: uuid.UUID, user: CurrentUser, db: DbSession):
    incident = load_incident(db, user, incident_id)
    inv = _latest(db, incident.id, MODE_STRESS)
    if inv is None:
        raise HTTPException(404, "No stress test has been run for this incident")
    return _out(inv)


@router.get("/{incident_id}/replay", response_model=InvestigationOut)
def latest_replay(incident_id: uuid.UUID, user: CurrentUser, db: DbSession):
    incident = load_incident(db, user, incident_id)
    inv = _latest(db, incident.id, MODE_REPLAY)
    if inv is None:
        raise HTTPException(404, "No replay has been run for this incident")
    return _out(inv)


@router.get("/{incident_id}/investigation", response_model=InvestigationOut)
def latest_investigation(incident_id: uuid.UUID, user: CurrentUser, db: DbSession):
    incident = load_incident(db, user, incident_id)
    inv = _latest(db, incident.id)
    if inv is None:
        raise HTTPException(404, "No investigation has been run for this incident")
    return _out(inv)


@router.get("/{incident_id}/status")
def investigation_status(incident_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    incident = load_incident(db, user, incident_id)
    inv = _latest(db, incident.id)
    if inv is None:
        return {"state": None, "investigation_id": None}
    return {"state": inv.state.value, "investigation_id": str(inv.id), "abstained": inv.abstained,
            "error": inv.error, "finished_at": inv.finished_at}


def _latest_graph(db: DbSession, incident_id: uuid.UUID) -> CausalGraph:
    inv = _latest(db, incident_id)
    if inv is None or not inv.result or not inv.result.get("graph"):
        raise HTTPException(404, "No causal graph: run an investigation first")
    return CausalGraph.model_validate(inv.result["graph"])


@router.get("/{incident_id}/graph", response_model=CausalGraph)
def causal_graph(incident_id: uuid.UUID, user: CurrentUser, db: DbSession):
    incident = load_incident(db, user, incident_id)
    return _latest_graph(db, incident.id)


@router.get("/{incident_id}/graph.graphml")
def causal_graph_graphml(incident_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Response:
    incident = load_incident(db, user, incident_id)
    return Response(
        content=to_graphml(_latest_graph(db, incident.id)),
        media_type="application/graphml+xml",
        headers={"Content-Disposition": f'attachment; filename="failtrace-{incident.id}.graphml"'},
    )


@router.get("/{incident_id}/failure-map")
def failure_map(incident_id: uuid.UUID, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    """Service-level map of what failed, in what order and why (from the latest diagnosis, if any)."""
    incident = load_incident(db, user, incident_id)
    events, _ = load_incident_events(db, incident)
    if not events:
        raise HTTPException(409, "Upload log evidence first")
    names = {str(fid): name for fid, name in db.execute(
        select(UploadedFile.id, UploadedFile.original_filename).where(UploadedFile.incident_id == incident.id))}
    inv = _latest(db, incident.id)
    diagnosis = None
    if inv is not None and inv.result and inv.state.value in ("completed", "abstained"):
        diagnosis = DiagnosisOutput.model_validate(inv.result["diagnosis"])
    out = build_failure_map(events, diagnosis, names)
    hyps = diagnosis.root_cause_hypotheses if diagnosis else []
    out["investigation_id"] = str(inv.id) if inv else None
    out["backend"] = inv.result.get("backend") if inv and inv.result else None
    # When the diagnosis was withheld, name the leading candidate so the map can say what is suspected.
    out["candidate"] = (CATEGORY_LABELS[hyps[0].category] if hyps and diagnosis.abstain else None)
    return out


@router.get("/{incident_id}/hypotheses")
def hypotheses(incident_id: uuid.UUID, user: CurrentUser, db: DbSession) -> list[dict[str, Any]]:
    incident = load_incident(db, user, incident_id)
    inv = _latest(db, incident.id)
    if inv is None or not inv.result:
        return []
    return inv.result["diagnosis"]["root_cause_hypotheses"]
