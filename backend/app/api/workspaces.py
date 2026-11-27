from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from app.api.audit import record_audit
from app.auth.deps import AppSettings, CurrentUser, DbSession, require_membership
from app.calibration.reliability import (
    DEFAULT_RISK_TARGET,
    RISK_TARGET_SETTING,
    RISK_TARGETS,
    is_allowed_risk_target,
    load_model,
    workspace_risk_target,
)
from app.database.models import Workspace, WorkspaceMember, WorkspaceRole
from app.inference.registry import backend_name
from app.schemas.api import (
    GateOut,
    OperatingPointOut,
    WorkspaceCreate,
    WorkspaceOut,
    WorkspaceReliabilityOut,
    WorkspaceSettingsUpdate,
    WorkspaceWithRole,
)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

_ADMIN_ROLES = {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}
_NOTE = ("Coverage and risk were measured on FailTrace-Lab's calibration system, not on your incidents. "
         "They show the trade-off's direction and rough size; they are not guarantees.")


@router.get("", response_model=list[WorkspaceWithRole])
def list_workspaces(user: CurrentUser, db: DbSession):
    rows = db.execute(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id)
        .order_by(Workspace.created_at)
    ).all()
    return [
        WorkspaceWithRole(**WorkspaceOut.model_validate(ws).model_dump(), role=role.value)
        for ws, role in rows
    ]


@router.post("", response_model=WorkspaceOut, status_code=201)
def create_workspace(body: WorkspaceCreate, request: Request, user: CurrentUser, db: DbSession):
    workspace = Workspace(name=body.name)
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER))
    record_audit(db, request, "workspace.create", user_id=user.id, workspace_id=workspace.id)
    db.commit()
    return workspace


def _reliability_view(workspace: Workspace, member: WorkspaceMember, settings) -> WorkspaceReliabilityOut:
    gates = []
    model = load_model(backend_name(settings))
    if model is not None:
        gates.append(GateOut(model=f"reliability-{model.method}", calibrated_on=model.calibrated_on,
                             default_risk_target=model.target_risk,
                             operating_points=[OperatingPointOut(**p) for p in model.operating_points]))
    target = workspace_risk_target(workspace.settings)
    return WorkspaceReliabilityOut(
        workspace_id=workspace.id, risk_target=target,
        is_default=RISK_TARGET_SETTING not in (workspace.settings or {}),
        allowed_risk_targets=list(RISK_TARGETS), can_edit=member.role in _ADMIN_ROLES, gates=gates, note=_NOTE)


@router.get("/{workspace_id}/reliability", response_model=WorkspaceReliabilityOut)
def get_reliability_settings(workspace_id: uuid.UUID, user: CurrentUser, db: DbSession, settings: AppSettings):
    member = require_membership(db, user, workspace_id)
    return _reliability_view(db.get(Workspace, workspace_id), member, settings)


@router.patch("/{workspace_id}/settings", response_model=WorkspaceReliabilityOut)
def update_settings(workspace_id: uuid.UUID, body: WorkspaceSettingsUpdate, request: Request,
                    user: CurrentUser, db: DbSession, settings: AppSettings):
    member = require_membership(db, user, workspace_id)
    if member.role not in _ADMIN_ROLES:
        raise HTTPException(403, "Only workspace owners and admins can change settings")
    if not is_allowed_risk_target(body.reliability_risk_target):
        raise HTTPException(422, f"reliability_risk_target must be one of {list(RISK_TARGETS)}")
    workspace = db.get(Workspace, workspace_id)
    before = workspace_risk_target(workspace.settings)
    new = float(next(t for t in RISK_TARGETS if abs(t - body.reliability_risk_target) < 1e-9))
    # Reassign (not mutate) so SQLAlchemy sees the JSON change.
    workspace.settings = {**(workspace.settings or {}), RISK_TARGET_SETTING: new}
    record_audit(db, request, "workspace.settings.update", user_id=user.id, workspace_id=workspace_id,
                 resource_type="workspace", resource_id=workspace_id,
                 details={RISK_TARGET_SETTING: {"from": before, "to": new},
                          "default": DEFAULT_RISK_TARGET})
    db.commit()
    db.refresh(workspace)
    return _reliability_view(workspace, member, settings)
