"""FastAPI dependencies for authentication and workspace-scoped authorisation."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.security import decode_access_token
from app.core.config import Settings, get_settings
from app.database.models import Incident, User, WorkspaceMember, WorkspaceRole
from app.database.session import get_db

_bearer = HTTPBearer(auto_error=False)

DbSession = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

_WRITE_ROLES = {WorkspaceRole.OWNER, WorkspaceRole.ADMIN, WorkspaceRole.MEMBER}


def get_current_user(
    db: DbSession,
    settings: AppSettings,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(401, "Missing bearer token")
    user_id = decode_access_token(credentials.credentials, settings)
    user = db.get(User, user_id) if user_id else None
    if user is None or not user.is_active:
        raise HTTPException(401, "Invalid or expired token")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_membership(db: Session, user: User, workspace_id: uuid.UUID) -> WorkspaceMember | None:
    return db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user.id
        )
    )


def require_membership(
    db: Session, user: User, workspace_id: uuid.UUID, *, write: bool = False
) -> WorkspaceMember:
    member = get_membership(db, user, workspace_id)
    # 404 rather than 403 so workspace existence is not disclosed to non-members.
    if member is None:
        raise HTTPException(404, "Workspace not found")
    if write and member.role not in _WRITE_ROLES:
        raise HTTPException(403, "Insufficient workspace role")
    return member


def load_incident(db: Session, user: User, incident_id: uuid.UUID, *, write: bool = False) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None or get_membership(db, user, incident.workspace_id) is None:
        raise HTTPException(404, "Incident not found")
    require_membership(db, user, incident.workspace_id, write=write)
    return incident


def client_request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)
