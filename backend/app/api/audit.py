"""Audit logging helper. Records who did what to which resource; never evidence content."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.database.models import AuditEvent


def record_audit(
    db: Session,
    request: Request,
    action: str,
    *,
    user_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: uuid.UUID | str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditEvent(
            action=action,
            user_id=user_id,
            workspace_id=workspace_id,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            request_id=getattr(request.state, "request_id", None),
            details=details or {},
        )
    )
