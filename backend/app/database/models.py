"""FailTrace relational schema.

Every user-owned row is reachable from a ``workspace_id``; authorisation checks join on it.
Deleting an incident cascades to all derived artefacts. Audit events survive deletion.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, IdMixin, TimestampMixin

CASCADE = "CASCADE"


def _fk(target: str, *, nullable: bool = False, ondelete: str = CASCADE) -> Any:
    return mapped_column(Uuid, ForeignKey(target, ondelete=ondelete), nullable=nullable, index=True)


# ---------------------------------------------------------------- enums
class WorkspaceRole(enum.StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


class InvestigationState(enum.StrEnum):
    """Explicit controller state machine states (spec section 19)."""

    QUEUED = "queued"
    INGESTING = "ingesting"
    PARSING = "parsing"
    SELECTING_EVIDENCE = "selecting_evidence"
    GENERATING_HYPOTHESES = "generating_hypotheses"
    VERIFYING_EVIDENCE = "verifying_evidence"
    REQUESTING_EVIDENCE = "requesting_evidence"
    STRESS_TESTING = "stress_testing"
    REPLAYING = "replaying"
    GENERATING_REMEDIATION = "generating_remediation"
    COMPLETED = "completed"
    ABSTAINED = "abstained"
    FAILED = "failed"
    CANCELLED = "cancelled"


class EvidenceRequestStatus(enum.StrEnum):
    PROPOSED = "proposed"
    ANSWERED = "answered"
    DECLINED = "declined"
    EXPIRED = "expired"


class VerificationStatus(enum.StrEnum):
    REFERENCE_VALID = "reference_valid"
    SEMANTICALLY_SUPPORTED = "semantically_supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    CONTRADICTED = "contradicted"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    UNVERIFIED = "unverified"


class EdgeOrigin(enum.StrEnum):
    OBSERVED = "observed"
    INFERRED = "inferred"


class DataOrigin(enum.StrEnum):
    REAL = "real"
    SIMULATED = "simulated"
    SYNTHETIC = "synthetic"
    USER = "user"


def _enum(e: type[enum.Enum]) -> Enum:
    return Enum(e, native_enum=False, length=32, values_callable=lambda x: [m.value for m in x])


# ---------------------------------------------------------------- identity
class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    memberships: Mapped[list[WorkspaceMember]] = relationship(back_populates="user")


class Workspace(IdMixin, TimestampMixin, Base):
    __tablename__ = "workspaces"
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    retention_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    store_raw_uploads: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    members: Mapped[list[WorkspaceMember]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )


class WorkspaceMember(IdMixin, TimestampMixin, Base):
    __tablename__ = "workspace_members"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id"),)
    workspace_id: Mapped[uuid.UUID] = _fk("workspaces.id")
    user_id: Mapped[uuid.UUID] = _fk("users.id")
    role: Mapped[WorkspaceRole] = mapped_column(_enum(WorkspaceRole), nullable=False)

    workspace: Mapped[Workspace] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")


# ---------------------------------------------------------------- incidents and evidence
class Incident(IdMixin, TimestampMixin, Base):
    __tablename__ = "incidents"
    __table_args__ = (Index("ix_incidents_workspace_created", "workspace_id", "created_at"),)
    workspace_id: Mapped[uuid.UUID] = _fk("workspaces.id")
    created_by: Mapped[uuid.UUID | None] = _fk("users.id", nullable=True, ondelete="SET NULL")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    environment: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    origin: Mapped[DataOrigin] = mapped_column(_enum(DataOrigin), default=DataOrigin.USER)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    onset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    files: Mapped[list[UploadedFile]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", passive_deletes=True
    )
    events: Mapped[list[LogEvent]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", passive_deletes=True
    )
    investigations: Mapped[list[Investigation]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", passive_deletes=True
    )


class UploadedFile(IdMixin, TimestampMixin, Base):
    __tablename__ = "uploaded_files"
    incident_id: Mapped[uuid.UUID] = _fk("incidents.id")
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # log, json, yaml, ...
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    encoding: Mapped[str] = mapped_column(String(40), nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    redacted_text: Mapped[str] = mapped_column(Text, nullable=False)
    redaction_report: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    # Evidence availability (DTM): when this artefact became available to the investigation.
    available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when the file answers a MED evidence request.
    evidence_request_id: Mapped[uuid.UUID | None] = _fk(
        "evidence_requests.id", nullable=True, ondelete="SET NULL"
    )

    incident: Mapped[Incident] = relationship(back_populates="files")


class LogEvent(IdMixin, TimestampMixin, Base):
    __tablename__ = "log_events"
    __table_args__ = (
        UniqueConstraint("incident_id", "event_key"),
        Index("ix_log_events_incident_ts", "incident_id", "occurred_at"),
    )
    incident_id: Mapped[uuid.UUID] = _fk("incidents.id")
    file_id: Mapped[uuid.UUID] = _fk("uploaded_files.id")
    event_key: Mapped[str] = mapped_column(String(32), nullable=False)  # stable "E0001"
    line_start: Mapped[int] = mapped_column(Integer, nullable=False)
    line_end: Mapped[int] = mapped_column(Integer, nullable=False)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    timestamp_raw: Mapped[str | None] = mapped_column(String(64))
    timezone_assumed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    severity: Mapped[str | None] = mapped_column(String(16), index=True)
    service: Mapped[str | None] = mapped_column(String(120), index=True)
    request_id: Mapped[str | None] = mapped_column(String(128), index=True)
    trace_id: Mapped[str | None] = mapped_column(String(128), index=True)
    process_id: Mapped[str | None] = mapped_column(String(32))
    thread_id: Mapped[str | None] = mapped_column(String(64))
    error_class: Mapped[str | None] = mapped_column(String(200))
    error_code: Mapped[str | None] = mapped_column(String(64))
    template_id: Mapped[str | None] = mapped_column(String(32))
    template: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    stack_trace: Mapped[str | None] = mapped_column(Text)
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    incident: Mapped[Incident] = relationship(back_populates="events")


class ModelVersion(IdMixin, TimestampMixin, Base):
    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("name", "version"),)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    backend: Mapped[str] = mapped_column(String(32), nullable=False)
    base_model: Mapped[str | None] = mapped_column(String(200))
    license: Mapped[str | None] = mapped_column(String(64))
    artifact_uri: Mapped[str | None] = mapped_column(String(500))
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)


# ---------------------------------------------------------------- investigations
class Investigation(IdMixin, TimestampMixin, Base):
    __tablename__ = "investigations"
    __table_args__ = (Index("ix_investigations_state", "state"),)
    incident_id: Mapped[uuid.UUID] = _fk("incidents.id")
    model_version_id: Mapped[uuid.UUID | None] = _fk(
        "model_versions.id", nullable=True, ondelete="SET NULL"
    )
    state: Mapped[InvestigationState] = mapped_column(
        _enum(InvestigationState), default=InvestigationState.QUEUED, nullable=False
    )
    mode: Mapped[str] = mapped_column(String(16), default="basic", nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    claimed_by: Mapped[str | None] = mapped_column(String(64))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # validated DiagnosisOutput
    abstained: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reliability: Mapped[float | None] = mapped_column(Float)
    model_calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    incident: Mapped[Incident] = relationship(back_populates="investigations")
    hypotheses: Mapped[list[RootCauseHypothesis]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class DiagnosticBudget(IdMixin, TimestampMixin, Base):
    __tablename__ = "diagnostic_budgets"
    investigation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("investigations.id", ondelete=CASCADE), unique=True, nullable=False
    )
    max_model_calls: Mapped[int] = mapped_column(Integer, default=8)
    max_tokens: Mapped[int] = mapped_column(Integer, default=32_000)
    max_evidence_requests: Mapped[int] = mapped_column(Integer, default=3)
    max_replay_checkpoints: Mapped[int] = mapped_column(Integer, default=6)
    max_perturbation_trials: Mapped[int] = mapped_column(Integer, default=3)
    evidence_cost_budget: Mapped[float] = mapped_column(Float, default=1.0)
    evidence_cost_spent: Mapped[float] = mapped_column(Float, default=0.0)


class RootCauseHypothesis(IdMixin, TimestampMixin, Base):
    __tablename__ = "root_cause_hypotheses"
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    # Ranking score. Not a probability unless ``is_calibrated`` is true.
    score: Mapped[float | None] = mapped_column(Float)
    is_calibrated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    affected_services: Mapped[list[str]] = mapped_column(JSON, default=list)
    missing_evidence: Mapped[list[str]] = mapped_column(JSON, default=list)
    verification_requirements: Mapped[list[str]] = mapped_column(JSON, default=list)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        _enum(VerificationStatus), default=VerificationStatus.UNVERIFIED
    )


class EvidenceReference(IdMixin, TimestampMixin, Base):
    __tablename__ = "evidence_references"
    hypothesis_id: Mapped[uuid.UUID] = _fk("root_cause_hypotheses.id")
    event_id: Mapped[uuid.UUID] = _fk("log_events.id")
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # supporting | contradicting
    status: Mapped[VerificationStatus] = mapped_column(
        _enum(VerificationStatus), default=VerificationStatus.UNVERIFIED
    )
    note: Mapped[str | None] = mapped_column(Text)


class EvidenceRequest(IdMixin, TimestampMixin, Base):
    """One MED acquisition step; the ordered set per investigation is the acquisition session."""

    __tablename__ = "evidence_requests"
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    artifact_type: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    expected_information_gain: Mapped[float] = mapped_column(Float, nullable=False)
    acquisition_cost: Mapped[float] = mapped_column(Float, nullable=False)
    utility: Mapped[float] = mapped_column(Float, nullable=False)
    cost_breakdown: Mapped[dict[str, float]] = mapped_column(JSON, default=dict)
    status: Mapped[EvidenceRequestStatus] = mapped_column(
        _enum(EvidenceRequestStatus), default=EvidenceRequestStatus.PROPOSED
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entropy_before: Mapped[float | None] = mapped_column(Float)
    entropy_after: Mapped[float | None] = mapped_column(Float)


class ReplayCheckpoint(IdMixin, TimestampMixin, Base):
    __tablename__ = "replay_checkpoints"
    __table_args__ = (UniqueConstraint("investigation_id", "sequence"),)
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    visible_event_count: Mapped[int] = mapped_column(Integer, nullable=False)
    top_category: Mapped[str | None] = mapped_column(String(64))
    reliability: Mapped[float | None] = mapped_column(Float)
    abstained: Mapped[bool] = mapped_column(Boolean, default=False)
    diagnosis: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class HypothesisRevision(IdMixin, TimestampMixin, Base):
    __tablename__ = "hypothesis_revisions"
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    checkpoint_id: Mapped[uuid.UUID | None] = _fk("replay_checkpoints.id", nullable=True)
    from_category: Mapped[str | None] = mapped_column(String(64))
    to_category: Mapped[str | None] = mapped_column(String(64))
    trigger_event_keys: Mapped[list[str]] = mapped_column(JSON, default=list)


class PerturbationTrial(IdMixin, TimestampMixin, Base):
    __tablename__ = "perturbation_trials"
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    transformation: Mapped[str] = mapped_column(String(64), nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    top_category: Mapped[str | None] = mapped_column(String(64))
    agrees_with_original: Mapped[bool | None] = mapped_column(Boolean)
    evidence_jaccard: Mapped[float | None] = mapped_column(Float)
    graph_edge_f1: Mapped[float | None] = mapped_column(Float)
    diagnosis: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class StabilityEvaluation(IdMixin, TimestampMixin, Base):
    __tablename__ = "stability_evaluations"
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    rcsi: Mapped[float] = mapped_column(Float, nullable=False)
    valid_trials: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_stability: Mapped[float | None] = mapped_column(Float)
    graph_stability: Mapped[float | None] = mapped_column(Float)
    remediation_stability: Mapped[float | None] = mapped_column(Float)
    abstention_stability: Mapped[float | None] = mapped_column(Float)
    is_unstable: Mapped[bool] = mapped_column(Boolean, nullable=False)


class CausalNode(IdMixin, TimestampMixin, Base):
    __tablename__ = "causal_nodes"
    __table_args__ = (UniqueConstraint("investigation_id", "node_key"),)
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    node_key: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # service|event|hypothesis|failure
    label: Mapped[str] = mapped_column(String(300), nullable=False)
    event_id: Mapped[uuid.UUID | None] = _fk("log_events.id", nullable=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class CausalEdge(IdMixin, TimestampMixin, Base):
    __tablename__ = "causal_edges"
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    source_id: Mapped[uuid.UUID] = _fk("causal_nodes.id")
    target_id: Mapped[uuid.UUID] = _fk("causal_nodes.id")
    relationship_type: Mapped[str] = mapped_column(String(32), nullable=False)
    origin: Mapped[EdgeOrigin] = mapped_column(_enum(EdgeOrigin), nullable=False)
    evidence_event_keys: Mapped[list[str]] = mapped_column(JSON, default=list)
    contradicted: Mapped[bool] = mapped_column(Boolean, default=False)


class RemediationRecommendation(IdMixin, TimestampMixin, Base):
    __tablename__ = "remediation_recommendations"
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    hypothesis_id: Mapped[uuid.UUID | None] = _fk("root_cause_hypotheses.id", nullable=True)
    template_key: Mapped[str | None] = mapped_column(String(64))  # allowlisted template, if any
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    steps: Mapped[list[str]] = mapped_column(JSON, default=list)
    verification_steps: Mapped[list[str]] = mapped_column(JSON, default=list)
    risk: Mapped[str] = mapped_column(String(16), default="unknown")


class VerificationRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "verification_runs"
    remediation_id: Mapped[uuid.UUID] = _fk("remediation_recommendations.id")
    scenario_key: Mapped[str] = mapped_column(String(64), nullable=False)
    scope: Mapped[str] = mapped_column(String(16), default="sandbox")  # sandbox | production
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    health_before: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    health_after: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    logs_excerpt: Mapped[str | None] = mapped_column(Text)


class Report(IdMixin, TimestampMixin, Base):
    __tablename__ = "reports"
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    format: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)


class EvaluationRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "evaluation_runs"
    model_version_id: Mapped[uuid.UUID | None] = _fk(
        "model_versions.id", nullable=True, ondelete="SET NULL"
    )
    benchmark: Mapped[str] = mapped_column(String(64), nullable=False)
    subset: Mapped[str] = mapped_column(String(64), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    git_commit: Mapped[str | None] = mapped_column(String(64))


class UserFeedback(IdMixin, TimestampMixin, Base):
    __tablename__ = "user_feedback"
    investigation_id: Mapped[uuid.UUID] = _fk("investigations.id")
    user_id: Mapped[uuid.UUID | None] = _fk("users.id", nullable=True, ondelete="SET NULL")
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)  # correct|incorrect|partial
    correct_category: Mapped[str | None] = mapped_column(String(64))
    comment: Mapped[str | None] = mapped_column(Text)


class AuditEvent(IdMixin, TimestampMixin, Base):
    """Security-relevant actions. Never stores evidence content."""

    __tablename__ = "audit_events"
    workspace_id: Mapped[uuid.UUID | None] = _fk("workspaces.id", nullable=True, ondelete="SET NULL")
    user_id: Mapped[uuid.UUID | None] = _fk("users.id", nullable=True, ondelete="SET NULL")
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str | None] = mapped_column(String(64))
    resource_id: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
