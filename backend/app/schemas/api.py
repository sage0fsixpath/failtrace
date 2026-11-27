"""Request/response models for the REST API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

T = TypeVar("T")


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


# ---- auth
class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=256)
    display_name: str | None = Field(default=None, max_length=120)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int


class UserOut(ORMModel):
    id: uuid.UUID
    email: str
    display_name: str | None


# ---- workspaces
class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class WorkspaceOut(ORMModel):
    id: uuid.UUID
    name: str
    retention_days: int
    created_at: datetime


class WorkspaceWithRole(WorkspaceOut):
    role: str


class WorkspaceSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reliability_risk_target: float = Field(
        description="Accepted share of wrong answers among answered incidents; one of the calibrated presets")


class OperatingPointOut(BaseModel):
    risk_target: float
    threshold: float
    coverage: float = Field(description="Share of calibration-system incidents answered at this target")
    selective_risk: float = Field(description="Share of those answers that were wrong (calibration system)")
    feasible: bool


class GateOut(BaseModel):
    model: str
    calibrated_on: str
    default_risk_target: float
    operating_points: list[OperatingPointOut]


class WorkspaceReliabilityOut(BaseModel):
    workspace_id: uuid.UUID
    risk_target: float
    is_default: bool
    allowed_risk_targets: list[float]
    can_edit: bool
    gates: list[GateOut]
    note: str


# ---- incidents
class IncidentCreate(BaseModel):
    workspace_id: uuid.UUID
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    environment: dict[str, str] = Field(default_factory=dict, max_length=20)


class IncidentOut(ORMModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    description: str | None
    environment: dict[str, Any]
    is_demo: bool
    created_at: datetime
    expires_at: datetime | None


class IncidentDetail(IncidentOut):
    file_count: int
    event_count: int


# ---- files and events
class RedactionSummary(BaseModel):
    total: int
    by_category: dict[str, int]


class UploadedFileOut(ORMModel):
    id: uuid.UUID
    original_filename: str
    kind: str
    size_bytes: int
    sha256: str
    encoding: str
    line_count: int
    created_at: datetime


class UploadResult(BaseModel):
    file: UploadedFileOut
    events_created: int
    redaction: RedactionSummary


class FileLines(BaseModel):
    file_id: uuid.UUID
    filename: str
    start: int
    end: int
    total_lines: int
    lines: list[str]


class LogEventOut(ORMModel):
    id: uuid.UUID
    event_key: str
    file_id: uuid.UUID
    line_start: int
    line_end: int
    occurred_at: datetime | None
    timezone_assumed: bool
    severity: str | None
    service: str | None
    request_id: str | None
    trace_id: str | None
    error_class: str | None
    error_code: str | None
    template_id: str | None
    template: str | None
    message: str
    stack_trace: str | None
    occurrence_count: int
    # User-controlled text detection (app.events.untrusted); never used as diagnostic evidence.
    untrusted_text: bool = False
    injection_suspected: bool = False

    @model_validator(mode="before")
    @classmethod
    def _untrusted_flags(cls, data: Any) -> Any:
        attrs = getattr(data, "attributes", None)
        if isinstance(attrs, dict):
            return {**{k: getattr(data, k) for k in cls.model_fields if hasattr(data, k)},
                    "untrusted_text": bool(attrs.get("untrusted_spans")),
                    "injection_suspected": bool(attrs.get("injection_suspected"))}
        return data
