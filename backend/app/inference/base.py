"""Common interface for every diagnostic backend (rule-based, local GPU, llama.cpp, remote)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from app.schemas.diagnosis import DiagnosisOutput
from app.schemas.events import NormalizedEvent


@dataclass(frozen=True)
class DiagnosisRequest:
    incident_title: str
    events: list[NormalizedEvent]  # already bounded by evidence selection
    environment: dict[str, str] = field(default_factory=dict)
    file_line_counts: dict[str, int] = field(default_factory=dict)  # original filename -> lines


@runtime_checkable
class DiagnosticModel(Protocol):
    name: str
    version: str
    is_baseline: bool

    def diagnose(self, request: DiagnosisRequest) -> DiagnosisOutput: ...
