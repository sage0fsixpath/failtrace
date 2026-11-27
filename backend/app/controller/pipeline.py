"""The diagnostic pipeline on a given set of events, with no database access.

selection -> model -> verifier -> reliability gate -> causal graph. The investigation controller runs
it once on all evidence. DTM runs it on each availability prefix, and RCSI on each transformed copy.
So every module sees exactly the same pipeline, and the research modules stay free of database code.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from app.calibration.reliability import ReliabilityModel, assess_and_gate
from app.causal_graph.builder import build_graph, to_schema
from app.evidence.selection import SelectionConfig, select_evidence
from app.evidence.verifier import verify_diagnosis
from app.inference.base import DiagnosisRequest, DiagnosticModel
from app.schemas.diagnosis import (
    CausalGraph,
    DiagnosisOutput,
    EvidenceSelection,
    ReliabilityAssessment,
    VerificationReport,
)
from app.schemas.events import NormalizedEvent


@dataclass(frozen=True)
class PipelineContext:
    model: DiagnosticModel
    line_counts: dict[str, int]  # source_file -> lines (for the verifier's line checks)
    file_line_counts: dict[str, int] = field(default_factory=dict)  # original filename -> lines (model input)
    environment: dict[str, str] = field(default_factory=dict)
    title: str = ""
    gate: ReliabilityModel | None = None
    risk_target: float | None = None
    selection_config: SelectionConfig | None = None


@dataclass(frozen=True)
class PipelineOutput:
    selection: EvidenceSelection
    selected: list[NormalizedEvent]
    diagnosis: DiagnosisOutput
    verification: VerificationReport
    assessment: ReliabilityAssessment | None
    graph: CausalGraph

    @property
    def top_category(self) -> str | None:
        """The diagnosis given, or None when it abstained (after verification and the gate)."""
        hyps = self.diagnosis.root_cause_hypotheses
        return None if self.diagnosis.abstain or not hyps else hyps[0].category.value

    @property
    def top_ranked(self) -> str | None:
        """Highest-ranked candidate, even when the diagnosis was withheld."""
        hyps = self.diagnosis.root_cause_hypotheses
        return hyps[0].category.value if hyps else None


def diagnose_events(events: Sequence[NormalizedEvent], ctx: PipelineContext,
                    on_stage: Callable[[str], None] | None = None) -> PipelineOutput:
    stage = on_stage or (lambda _s: None)
    stage("selecting_evidence")
    selection = select_evidence(list(events), ctx.selection_config)
    keys = {s.event_key for s in selection.selected}
    selected = [e for e in events if e.event_key in keys]

    stage("generating_hypotheses")
    raw = ctx.model.diagnose(DiagnosisRequest(incident_title=ctx.title, events=selected,
                                              environment=dict(ctx.environment),
                                              file_line_counts=dict(ctx.file_line_counts)))

    stage("verifying_evidence")
    # Verify against the *selected* evidence: the model may only cite what it was shown.
    diagnosis, report = verify_diagnosis(raw, selected, ctx.line_counts)
    assessment = None
    if ctx.gate is not None:  # backends without calibration are not gated
        diagnosis, assessment = assess_and_gate(diagnosis, selected, ctx.gate, risk_target=ctx.risk_target)
    graph = to_schema(build_graph(diagnosis, selected))
    return PipelineOutput(selection, selected, diagnosis, report, assessment, graph)
