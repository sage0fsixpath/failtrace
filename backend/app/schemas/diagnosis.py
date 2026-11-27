"""Structured diagnosis output (spec section 21) shared by every DiagnosticModel backend.

Scores are *ranking scores*. They are never probabilities unless a calibration step has set
``calibrated=True`` using held-out data (Phase 9).
"""

from __future__ import annotations

import enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RootCauseCategory(enum.StrEnum):
    DB_CONNECTION_REFUSED = "db_connection_refused"
    DB_AUTH_FAILURE = "db_auth_failure"
    DB_POOL_EXHAUSTION = "db_pool_exhaustion"
    DB_MIGRATION_FAILURE = "db_migration_failure"
    INCORRECT_SERVICE_PORT = "incorrect_service_port"
    DNS_RESOLUTION_FAILURE = "dns_resolution_failure"
    MISSING_ENV_VAR = "missing_env_var"
    INVALID_CONFIGURATION = "invalid_configuration"
    DEPENDENCY_INCOMPATIBILITY = "dependency_incompatibility"
    MEMORY_EXHAUSTION = "memory_exhaustion"
    NETWORK_FAILURE = "network_failure"
    REQUEST_TIMEOUT = "request_timeout"
    UPSTREAM_UNAVAILABLE = "upstream_unavailable"
    FAILED_HEALTH_CHECK = "failed_health_check"
    APPLICATION_STARTUP_FAILURE = "application_startup_failure"
    UNKNOWN = "unknown"


CATEGORY_LABELS: dict[RootCauseCategory, str] = {
    RootCauseCategory.DB_CONNECTION_REFUSED: "Database unreachable (connection refused)",
    RootCauseCategory.DB_AUTH_FAILURE: "Database authentication failure",
    RootCauseCategory.DB_POOL_EXHAUSTION: "Database connection exhaustion",
    RootCauseCategory.DB_MIGRATION_FAILURE: "Database migration / schema mismatch",
    RootCauseCategory.INCORRECT_SERVICE_PORT: "Incorrect service port",
    RootCauseCategory.DNS_RESOLUTION_FAILURE: "Hostname resolution failure",
    RootCauseCategory.MISSING_ENV_VAR: "Missing environment variable",
    RootCauseCategory.INVALID_CONFIGURATION: "Invalid configuration",
    RootCauseCategory.DEPENDENCY_INCOMPATIBILITY: "Dependency incompatibility",
    RootCauseCategory.MEMORY_EXHAUSTION: "Memory exhaustion",
    RootCauseCategory.NETWORK_FAILURE: "Network failure",
    RootCauseCategory.REQUEST_TIMEOUT: "Request timeout",
    RootCauseCategory.UPSTREAM_UNAVAILABLE: "Upstream service unavailable",
    RootCauseCategory.FAILED_HEALTH_CHECK: "Failed health check",
    RootCauseCategory.APPLICATION_STARTUP_FAILURE: "Application startup failure",
    RootCauseCategory.UNKNOWN: "Unknown",
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CausalEdgeClaim(_Strict):
    source: str = Field(description="Event key of the cause")
    target: str = Field(description="Event key of the effect")
    relationship: Literal["causes", "precedes", "same_request", "propagates_to"]
    evidence_ids: list[str] = Field(default_factory=list)
    origin: Literal["observed", "inferred"]


class Hypothesis(_Strict):
    category: RootCauseCategory
    explanation: str
    score: float = Field(ge=0, description="Ranking score; not a probability unless calibrated")
    calibrated: bool = False
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradictory_evidence_ids: list[str] = Field(default_factory=list)
    alternative_explanations: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    verification_requirements: list[str] = Field(default_factory=list)
    affected_services: list[str] = Field(default_factory=list)


class EvidenceRequestSuggestion(_Strict):
    artifact_type: str
    description: str


class RemediationSuggestion(_Strict):
    template_key: str
    title: str
    steps: list[str]


class DiagnosisOutput(_Strict):
    incident_summary: str
    observed_facts: list[str] = Field(default_factory=list)
    root_cause_hypotheses: list[Hypothesis] = Field(default_factory=list)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradictory_evidence_ids: list[str] = Field(default_factory=list)
    failure_chain: list[CausalEdgeClaim] = Field(default_factory=list)
    affected_services: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    recommended_evidence_requests: list[EvidenceRequestSuggestion] = Field(default_factory=list)
    recommended_fixes: list[RemediationSuggestion] = Field(default_factory=list)
    verification_steps: list[str] = Field(default_factory=list)
    uncertainty_level: Literal["low", "medium", "high"]
    abstain: bool = False
    limitations: list[str] = Field(default_factory=list)


class SelectedEvidence(_Strict):
    event_key: str
    score: float
    reasons: list[str]


class EvidenceSelection(_Strict):
    total_events: int
    selected: list[SelectedEvidence]
    budget_events: int
    truncated: bool


class VerificationIssue(_Strict):
    severity: Literal["error", "warning"]
    code: str
    message: str
    evidence_ids: list[str] = Field(default_factory=list)


class HypothesisVerification(_Strict):
    category: RootCauseCategory
    status: Literal[
        "reference_valid", "semantically_supported", "partially_supported",
        "contradicted", "insufficient_evidence", "unverified",
    ]
    valid_supporting: int
    contradicting: int


class VerificationReport(_Strict):
    hypotheses: list[HypothesisVerification]
    issues: list[VerificationIssue]
    removed_references: list[str]
    forced_abstain: bool
    semantic_check: Literal["not_performed"] = "not_performed"


class GraphNode(_Strict):
    id: str
    kind: Literal["hypothesis", "event", "failure", "service"]
    label: str
    event_key: str | None = None
    service: str | None = None
    severity: str | None = None
    category: RootCauseCategory | None = None
    primary: bool = False  # the top-ranked, non-abstained hypothesis
    layer: int = Field(ge=0, description="Column for left-to-right layout")
    row: int = Field(ge=0, description="Position within the column")


class GraphEdge(_Strict):
    id: str
    source: str
    target: str
    relationship: Literal[
        "supported_by", "contradicts", "causes", "precedes", "same_request", "propagates_to", "occurred_in"
    ]
    origin: Literal["observed", "inferred"]
    evidence_ids: list[str] = Field(default_factory=list)
    contradicted: bool = False


class CausalGraph(_Strict):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    root_cause_count: int = Field(description="Hypotheses with disjoint supporting evidence (independent causes)")
    is_acyclic: bool


class ReliabilityAssessment(_Strict):
    probability: float = Field(ge=0, le=1,
                               description="Estimated P(diagnosis correct); lab-calibrated, not a guarantee")
    threshold: float
    accepted: bool
    risk_target: float = Field(default=0.10, description="Workspace's accepted share of wrong answers")
    model: str
    calibrated_on: str
    features: dict[str, float]


class InvestigationResult(_Strict):
    backend: str
    model_version: str
    is_baseline: bool
    duration_ms: float
    selection: EvidenceSelection
    diagnosis: DiagnosisOutput
    verification: VerificationReport
    graph: CausalGraph | None = None
    reliability: ReliabilityAssessment | None = None
