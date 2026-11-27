"""Incident record schema (spec section 13). Exported as JSON Schema to datasets/schemas/."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Split = Literal["train", "validation", "test", "test_ood", "calibration"]
Subset = Literal["standard", "multi_fault", "incomplete", "adversarial"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceFile(_Strict):
    name: str
    text: str = Field(description="Log text as an investigator would upload it")


class EventRecord(_Strict):
    event_id: str
    file: str
    line_start: int
    line_end: int
    timestamp: str | None
    available_at: str | None = Field(description="When this evidence reached the investigation (DTM)")
    service: str | None
    severity: str | None
    error_class: str | None
    message: str
    occurrence_count: int
    gold_role: Literal["root", "effect", "adversarial", "distractor", "background"]
    gold_fault: int | None = Field(default=None, description="Index of the injected fault (root/effect events)")


class GenerationChoice(_Strict):
    """Which phrasing / fault-variant option the lab drew (side channel; never in log text)."""

    kind: Literal["pick", "variant"]
    site: str = Field(description="Lab function and line that made the choice")
    index: int = Field(ge=0, description="Index within the full option list")
    options: int = Field(ge=1)
    line: int = Field(ge=0, description="Index of the log line written right after the choice")


class AdditionalRootCause(_Strict):
    """A second, independent root cause in a multi-fault incident."""

    category: str
    root_cause: str
    supporting_evidence: list[str]


class PropagationEdge(_Strict):
    source: str
    target: str
    relationship: Literal["causes"]


class EvidenceCandidate(_Strict):
    artifact: str
    cost: dict[str, float] = Field(description="minutes, effort (1-5), privacy (0-1), operational (0-1)")


class Provenance(_Strict):
    source: Literal["failtrace-lab"]
    generator_version: str
    method: str
    seed: int
    run: int
    host_platform: str
    python: str


class IncidentRecord(_Strict):
    incident_id: str
    family_id: str = Field(description="All records of one family always share a split")
    # Defaults keep v0.1.0 records (which predate these fields) loadable.
    subset: Subset = Field(
        default="standard",
        description="standard | multi_fault | incomplete (root lines removed) | adversarial (false-claim text)",
    )
    derived_from: str | None = Field(default=None, description="Base incident of an incomplete variant")
    system: str
    format_variant: str = "default"
    vocabulary: Literal["seen", "heldout", "calib"] = Field(
        default="seen", description="Phrasing/exception-variant pool (held-out system uses 'heldout')"
    )
    scenario: str
    designation: Literal["real", "simulated", "synthetic"]
    provenance: Provenance
    license: str
    environment: dict[str, str]
    incident_onset: str | None
    files: list[SourceFile]
    events: list[EventRecord]
    root_cause: str
    root_cause_category: str = Field(description="Primary (earliest) root cause; 'unknown' for healthy incidents")
    supporting_evidence: list[str]
    additional_root_causes: list[AdditionalRootCause] = Field(default_factory=list)
    adversarial_claim: str | None = Field(
        default=None, description="False category claimed by injected text (adversarial subset)"
    )
    evidence_complete: bool = Field(default=True, description="False when the evidence for the true cause was removed")
    contradictory_evidence: list[str]
    alternative_hypotheses: list[str]
    failure_propagation: list[PropagationEdge]
    missing_evidence_candidates: list[EvidenceCandidate]
    remediation: list[str]
    generation_choices: list[GenerationChoice] = Field(
        default_factory=list, description="Lab phrasing/variant choices (v0.5+); for shift-simulation folds only"
    )
    verification_outcome: Literal["not_run", "sandbox_verified", "sandbox_failed"]
    annotation_confidence: Literal["by_construction", "high", "medium", "low"]
    abstain: bool = Field(description="Expected behaviour is to abstain: healthy incidents and incomplete evidence")
    split: Split | None = None
