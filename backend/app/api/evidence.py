"""FailTrace-MED API: what evidence to collect next, and the record of what was asked.

The acquisition session spans every diagnosis of an incident: after the user uploads a requested
artifact and re-runs the diagnosis, the plan starts from the new diagnosis and the request history
so far.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.api.audit import record_audit
from app.auth.deps import CurrentUser, DbSession, load_incident
from app.database.models import EvidenceRequest, EvidenceRequestStatus, Investigation, InvestigationState
from app.inference.slm_prompt import EVIDENCE_KINDS
from app.med.planner import (
    ARTIFACT_COSTS,
    belief_from_ranking,
    cost_of,
    entropy,
    expected_information_gain,
    load_rank_hit,
    rank_requests,
    stop_reason,
)

router = APIRouter(prefix="/incidents", tags=["evidence"])
DEFAULT_REQUEST_BUDGET = 3
LIMITATIONS = (
    "Belief over causes comes from how often this backend ranked the true cause 1st/2nd/3rd on lab "
    "incidents. It is not a calibrated probability for your system.",
    "Which artifact can reveal which cause comes from FailTrace-Lab's scenario design (plus a hand-written "
    "mapping for four categories the lab doesn't simulate); it hasn't been measured on real artifacts.",
    "In lab simulations, the model's own list of missing evidence found the hidden cause more often than "
    "MED's ranking (62% vs 27% after three requests on an unseen system), so the model's list is recommended "
    "first when there is one.",
)


class CandidateOut(BaseModel):
    artifact: str
    description: str
    expected_information_gain_bits: float
    cost: float
    utility: float
    cost_breakdown: dict[str, float]
    rationale: str
    requested_by_model: bool


class RequestOut(BaseModel):
    id: uuid.UUID
    sequence: int
    artifact: str
    status: str
    rationale: str
    expected_information_gain_bits: float
    cost: float
    created_at: datetime
    answered_at: datetime | None


class PlanOut(BaseModel):
    decision: Literal["collect", "stop"]
    stop_reason: str | None
    diagnosis_given: bool
    backend: str
    belief: list[dict]
    entropy_bits: float
    recommended: CandidateOut | None
    candidates: list[CandidateOut]
    budget: dict[str, int]
    history: list[RequestOut]
    limitations: list[str]


class RequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artifact: str


class RequestUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["answered", "declined"]


def _latest_diagnosis(db, incident_id) -> Investigation:
    inv = db.scalar(select(Investigation).where(
        Investigation.incident_id == incident_id, Investigation.mode == "basic",
        Investigation.state.in_([InvestigationState.COMPLETED, InvestigationState.ABSTAINED]))
        .order_by(Investigation.created_at.desc()).limit(1))
    if inv is None or not inv.result:
        raise HTTPException(409, "Run a diagnosis first; the evidence plan starts from its hypotheses")
    return inv


def _history(db, incident_id) -> list[EvidenceRequest]:
    return list(db.scalars(select(EvidenceRequest).join(Investigation)
                           .where(Investigation.incident_id == incident_id).order_by(EvidenceRequest.sequence)))


def _req_out(r: EvidenceRequest) -> RequestOut:
    return RequestOut(id=r.id, sequence=r.sequence, artifact=r.artifact_type, status=r.status.value,
                      rationale=r.rationale, expected_information_gain_bits=r.expected_information_gain,
                      cost=r.acquisition_cost, created_at=r.created_at, answered_at=r.answered_at)


def _plan(db, incident_id) -> tuple[PlanOut, dict]:
    inv = _latest_diagnosis(db, incident_id)
    result = inv.result
    d = result["diagnosis"]
    ranked = [h["category"] for h in d["root_cause_hypotheses"]]
    backend = result["backend"]
    belief = belief_from_ranking(ranked, load_rank_hit(backend, d["abstain"])["rank_hit"])
    history = _history(db, incident_id)
    asked = [r.artifact_type for r in history]
    cands = rank_requests(belief, asked)
    model_asked = [k for k in (rr["artifact_type"] for rr in d.get("recommended_evidence_requests", []))
                   if k in EVIDENCE_KINDS and k not in asked] if backend == "failtrace-slm" else []
    reliability = result.get("reliability") or {}
    accepted = bool(not d["abstain"] and reliability.get("accepted"))
    reason = stop_reason(belief, cands, len(history), DEFAULT_REQUEST_BUDGET, accepted_by_gate=accepted)

    def out(c) -> CandidateOut:
        return CandidateOut(artifact=c.artifact, description=c.description,
                            expected_information_gain_bits=c.eig_bits, cost=c.cost, utility=c.utility,
                            cost_breakdown=c.cost_breakdown, rationale=c.rationale,
                            requested_by_model=c.artifact in model_asked)

    by_name = {c.artifact: c for c in cands}
    first = by_name.get(model_asked[0]) if model_asked else (cands[0] if cands else None)
    top = sorted(belief.items(), key=lambda kv: -kv[1])[:5]
    plan = PlanOut(
        decision="stop" if reason else "collect", stop_reason=reason, diagnosis_given=not d["abstain"],
        backend=backend, belief=[{"category": c, "belief": round(p, 4)} for c, p in top],
        entropy_bits=round(entropy(belief), 4), recommended=out(first) if first and not reason else None,
        candidates=[out(c) for c in cands[:6]],
        budget={"max_requests": DEFAULT_REQUEST_BUDGET, "used": len(history)},
        history=[_req_out(r) for r in history], limitations=list(LIMITATIONS),
    )
    return plan, {"investigation": inv, "belief": belief, "history": history}


@router.get("/{incident_id}/evidence-plan", response_model=PlanOut)
def evidence_plan(incident_id: uuid.UUID, user: CurrentUser, db: DbSession):
    incident = load_incident(db, user, incident_id)
    return _plan(db, incident.id)[0]


@router.post("/{incident_id}/evidence-requests", response_model=RequestOut, status_code=201)
def create_request(incident_id: uuid.UUID, body: RequestCreate, request: Request, user: CurrentUser, db: DbSession):
    """Record that the user will collect an artifact (a step of the acquisition session)."""
    incident = load_incident(db, user, incident_id, write=True)
    if body.artifact not in ARTIFACT_COSTS:
        raise HTTPException(422, "Unknown artifact type")
    plan, ctx = _plan(db, incident.id)
    if plan.budget["used"] >= plan.budget["max_requests"]:
        raise HTTPException(409, "The evidence request budget for this incident is used up")
    if any(r.artifact_type == body.artifact for r in ctx["history"]):
        raise HTTPException(409, "This artifact was already requested")
    cand = next(c for c in rank_requests(ctx["belief"], []) if c.artifact == body.artifact)
    seq = (db.scalar(select(func.max(EvidenceRequest.sequence)).join(Investigation)
                     .where(Investigation.incident_id == incident.id)) or 0) + 1
    row = EvidenceRequest(
        investigation_id=ctx["investigation"].id, sequence=seq, artifact_type=body.artifact,
        prompt=cand.description, rationale=cand.rationale,
        expected_information_gain=expected_information_gain(ctx["belief"], body.artifact),
        acquisition_cost=cost_of(body.artifact)[0], utility=cand.utility, cost_breakdown=cand.cost_breakdown,
        entropy_before=entropy(ctx["belief"]),
    )
    db.add(row)
    db.flush()
    record_audit(db, request, "evidence.request", user_id=user.id, workspace_id=incident.workspace_id,
                 resource_type="evidence_request", resource_id=row.id, details={"artifact": body.artifact})
    db.commit()
    return _req_out(row)


@router.patch("/{incident_id}/evidence-requests/{request_id}", response_model=RequestOut)
def update_request(incident_id: uuid.UUID, request_id: uuid.UUID, body: RequestUpdate, request: Request,
                   user: CurrentUser, db: DbSession):
    incident = load_incident(db, user, incident_id, write=True)
    row = db.scalar(select(EvidenceRequest).join(Investigation).where(
        EvidenceRequest.id == request_id, Investigation.incident_id == incident.id))
    if row is None:
        raise HTTPException(404, "Evidence request not found")
    row.status = EvidenceRequestStatus(body.status)
    row.answered_at = datetime.now(UTC) if body.status == "answered" else None
    record_audit(db, request, f"evidence.{body.status}", user_id=user.id, workspace_id=incident.workspace_id,
                 resource_type="evidence_request", resource_id=row.id, details={"artifact": row.artifact_type})
    db.commit()
    return _req_out(row)
