from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.audit import record_audit
from app.auth.deps import AppSettings, CurrentUser, DbSession, load_incident, require_membership
from app.core.rate_limit import upload_limiter
from app.database.models import AuditEvent, Incident, LogEvent, UploadedFile, Workspace
from app.ingestion.pipeline import process_upload
from app.ingestion.validation import UploadRejected
from app.schemas.api import (
    FileLines,
    IncidentCreate,
    IncidentDetail,
    IncidentOut,
    LogEventOut,
    Page,
    RedactionSummary,
    UploadedFileOut,
    UploadResult,
)

router = APIRouter(prefix="/incidents", tags=["incidents"])

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]


@router.post("", response_model=IncidentOut, status_code=201)
def create_incident(body: IncidentCreate, request: Request, user: CurrentUser, db: DbSession):
    require_membership(db, user, body.workspace_id, write=True)
    workspace = db.get(Workspace, body.workspace_id)
    assert workspace is not None
    incident = Incident(
        workspace_id=body.workspace_id,
        created_by=user.id,
        title=body.title,
        description=body.description,
        environment=body.environment,
        expires_at=datetime.now(UTC) + timedelta(days=workspace.retention_days),
    )
    db.add(incident)
    db.flush()
    record_audit(db, request, "incident.create", user_id=user.id,
                 workspace_id=body.workspace_id, resource_type="incident", resource_id=incident.id)
    db.commit()
    return incident


@router.get("", response_model=Page[IncidentOut])
def list_incidents(
    user: CurrentUser, db: DbSession, workspace_id: uuid.UUID, limit: Limit = 50, offset: Offset = 0
):
    require_membership(db, user, workspace_id)
    base = select(Incident).where(Incident.workspace_id == workspace_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    items = db.scalars(base.order_by(Incident.created_at.desc()).limit(limit).offset(offset)).all()
    return Page[IncidentOut](
        items=[IncidentOut.model_validate(i) for i in items], total=total, limit=limit, offset=offset
    )


@router.get("/{incident_id}", response_model=IncidentDetail)
def get_incident(incident_id: uuid.UUID, user: CurrentUser, db: DbSession):
    incident = load_incident(db, user, incident_id)
    files = db.scalar(select(func.count()).where(UploadedFile.incident_id == incident.id)) or 0
    events = db.scalar(select(func.count()).where(LogEvent.incident_id == incident.id)) or 0
    return IncidentDetail(
        **IncidentOut.model_validate(incident).model_dump(), file_count=files, event_count=events
    )


@router.delete("/{incident_id}", status_code=204)
def delete_incident(incident_id: uuid.UUID, request: Request, user: CurrentUser, db: DbSession):
    incident = load_incident(db, user, incident_id, write=True)
    record_audit(db, request, "incident.delete", user_id=user.id,
                 workspace_id=incident.workspace_id, resource_type="incident", resource_id=incident.id)
    db.delete(incident)
    db.commit()


def purge_expired(db: Session) -> int:
    """Delete incidents past their retention date, with their files, events and investigations.

    shortcut: runs only at API startup, so a server that is never restarted keeps expired incidents;
    add a periodic job when the API runs for days without restarts.
    """
    rows = db.scalars(select(Incident).where(Incident.expires_at < datetime.now(UTC))).all()
    for incident in rows:
        db.add(AuditEvent(action="incident.expire", workspace_id=incident.workspace_id,
                          resource_type="incident", resource_id=str(incident.id), details={}))
        db.delete(incident)
    db.commit()
    return len(rows)


@router.post("/{incident_id}/files", response_model=UploadResult, status_code=201)
def upload_file(
    incident_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
    file: Annotated[UploadFile, File(description="Log, trace, config or metrics file")],
):
    upload_limiter.check(str(user.id))
    incident = load_incident(db, user, incident_id, write=True)
    file_count = db.scalar(select(func.count()).where(UploadedFile.incident_id == incident.id)) or 0
    if file_count >= settings.max_files_per_incident:
        raise HTTPException(409, "File limit for this incident reached")

    # Read at most max+1 bytes so oversized uploads are rejected without buffering them fully.
    # sync handler: FastAPI runs it in a worker thread, so slow parsing doesn't block other requests
    data = file.file.read(settings.max_upload_bytes + 1)
    existing_events = db.scalar(select(func.count()).where(LogEvent.incident_id == incident.id)) or 0
    try:
        processed = process_upload(
            file.filename,
            data,
            max_bytes=settings.max_upload_bytes,
            start_index=existing_events + 1,
            reference_date=incident.onset_at or incident.created_at,
        )
    except UploadRejected as exc:
        status = 413 if exc.code == "too_large" else 422
        raise HTTPException(status, str(exc)) from exc
    finally:
        del data  # raw bytes are not retained (ADR-0003)

    stored = UploadedFile(
        incident_id=incident.id,
        original_filename=processed.upload.filename,
        kind=processed.upload.kind,
        size_bytes=processed.upload.size_bytes,
        sha256=processed.upload.sha256,
        encoding=processed.upload.encoding,
        line_count=processed.line_count,
        redacted_text=processed.redaction.text,
        redaction_report=processed.redaction.report(),
        available_at=datetime.now(UTC),
    )
    db.add(stored)
    db.flush()
    for ev in processed.events:
        db.add(LogEvent(
            incident_id=incident.id,
            file_id=stored.id,
            **ev.model_dump(exclude={"source_file"}),
        ))
    record_audit(
        db, request, "file.upload", user_id=user.id, workspace_id=incident.workspace_id,
        resource_type="uploaded_file", resource_id=stored.id,
        details={"kind": stored.kind, "size_bytes": stored.size_bytes,
                 "redactions": len(processed.redaction.redactions)},
    )
    try:
        db.commit()
    except IntegrityError as exc:  # another upload to this incident took the same event numbers first
        db.rollback()
        raise HTTPException(409, "Another upload to this incident is in progress; try again") from exc
    return UploadResult(
        file=UploadedFileOut.model_validate(stored),
        events_created=len(processed.events),
        redaction=RedactionSummary(
            total=len(processed.redaction.redactions), by_category=processed.redaction.categories
        ),
    )


@router.get("/{incident_id}/files", response_model=list[UploadedFileOut])
def list_files(incident_id: uuid.UUID, user: CurrentUser, db: DbSession):
    incident = load_incident(db, user, incident_id)
    return db.scalars(
        select(UploadedFile).where(UploadedFile.incident_id == incident.id).order_by(UploadedFile.created_at)
    ).all()


@router.get("/{incident_id}/files/{file_id}/lines", response_model=FileLines)
def get_file_lines(
    incident_id: uuid.UUID,
    file_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    start: Annotated[int, Query(ge=1)] = 1,
    end: Annotated[int | None, Query(ge=1)] = None,
):
    """Redacted source lines, for citation navigation. Capped at 1000 lines per request."""
    incident = load_incident(db, user, incident_id)
    stored = db.get(UploadedFile, file_id)
    if stored is None or stored.incident_id != incident.id:
        raise HTTPException(404, "File not found")
    lines = stored.redacted_text.split("\n")
    stop = min(end or start + 199, start + 999, len(lines))
    if start > len(lines):
        raise HTTPException(416, "Start line beyond end of file")
    return FileLines(
        file_id=stored.id, filename=stored.original_filename, start=start, end=stop,
        total_lines=len(lines), lines=lines[start - 1 : stop],
    )


@router.get("/{incident_id}/events", response_model=Page[LogEventOut])
def list_events(
    incident_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    limit: Limit = 200,
    offset: Offset = 0,
    severity: str | None = None,
    service: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
):
    incident = load_incident(db, user, incident_id)
    stmt = select(LogEvent).where(LogEvent.incident_id == incident.id)
    if severity:
        stmt = stmt.where(LogEvent.severity == severity.upper())
    if service:
        stmt = stmt.where(LogEvent.service == service)
    if q:
        stmt = stmt.where(LogEvent.message.contains(q, autoescape=True))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = db.scalars(stmt.order_by(LogEvent.event_key).limit(limit).offset(offset)).all()
    return Page[LogEventOut](
        items=[LogEventOut.model_validate(e) for e in items], total=total, limit=limit, offset=offset
    )
