"""Shared incident preparation for every evaluated method.

Each incident is parsed by the product pipeline and reduced to the *same* bounded evidence the
product would show a model (``select_evidence``). Methods only ever see ``IncidentView.shown``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.evidence.selection import select_evidence
from app.ingestion.pipeline import process_upload
from app.schemas.events import NormalizedEvent
from ftdataset.schema import IncidentRecord

ABSTAIN = "abstain"


@dataclass(frozen=True)
class IncidentView:
    record: IncidentRecord
    shown: list[NormalizedEvent]  # bounded, selected evidence in event-key order
    line_counts: dict[str, int]
    events: tuple[NormalizedEvent, ...] = ()  # every parsed event (used for temporal prefixes only)

    @property
    def gold(self) -> str:
        return ABSTAIN if self.record.abstain else self.record.root_cause_category

    @property
    def training_label(self) -> str:
        """Label used to fit learned baselines: the primary cause, or abstain (healthy/incomplete)."""
        return self.gold


@dataclass(frozen=True)
class MethodOutput:
    predicted: str  # category or "abstain"
    ranked: tuple[str, ...]  # categories in rank order, excluding "abstain"
    evidence: frozenset[str]  # cited event ids for the top category (empty if the method cannot cite)
    confidence: float | None = None  # probability of ``top_label`` (learned models only)
    top_label: str | None = None  # argmax label before abstention thresholding (may be "abstain")
    raw_score: float | None = None  # method's score for its top category (rule score or probability)
    margin: float | None = None  # top score minus runner-up score


class Method(Protocol):
    name: str
    cites_evidence: bool

    def fit(self, train: list[IncidentView], validation: list[IncidentView]) -> dict: ...

    def predict(self, view: IncidentView) -> MethodOutput: ...


def build_view(rec: IncidentRecord) -> IncidentView:
    events: list[NormalizedEvent] = []
    line_counts: dict[str, int] = {}
    next_index = 1
    for f in rec.files:
        processed = process_upload(f.name, f.text.encode("utf-8"), max_bytes=10 * 1024 * 1024, start_index=next_index)
        events += processed.events
        line_counts[f.name] = processed.line_count
        next_index += len(processed.events)
    if [e.event_key for e in events] != [e.event_id for e in rec.events]:
        raise RuntimeError(f"{rec.incident_id}: re-parsing produced different event ids (non-deterministic parse)")
    keep = {s.event_key for s in select_evidence(events).selected}
    return IncidentView(rec, [e for e in events if e.event_key in keep], line_counts, tuple(events))


def view_at(view: IncidentView, cutoff_iso: str) -> IncidentView:
    """The incident as an investigator would have seen it at ``cutoff_iso``: only events whose
    evidence had *arrived* (``available_at``) by then, re-selected with the same bounded selection.
    No later event, label or annotation is visible (DTM isolation)."""
    arrived = {e.event_id for e in view.record.events if e.available_at is not None and e.available_at <= cutoff_iso}
    visible = [e for e in view.events if e.event_key in arrived]
    if not visible:
        return IncidentView(view.record, [], view.line_counts, ())
    keep = {s.event_key for s in select_evidence(visible).selected}
    return IncidentView(view.record, [e for e in visible if e.event_key in keep], view.line_counts, tuple(visible))
