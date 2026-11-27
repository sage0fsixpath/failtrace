"""Bounded evidence selection.

Large incidents are never passed whole to a diagnostic model. Each event receives a transparent,
additive relevance score from deterministic signals; the highest-scoring events are kept within an
event budget and returned in chronological (event-key) order with the reasons they were chosen.

Weights are documented constants, not learned. They are a baseline to be evaluated in
FailTrace-Bench independently of diagnosis (spec section 11).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from app.events.untrusted import is_injection_suspected, trusted_text
from app.schemas.diagnosis import EvidenceSelection, SelectedEvidence
from app.schemas.events import NormalizedEvent

SEVERITY_WEIGHT = {"CRITICAL": 1.0, "ERROR": 0.8, "WARNING": 0.4, "INFO": 0.1, "DEBUG": 0.0}
UNKNOWN_SEVERITY_WEIGHT = 0.15
ERROR_SIGNAL_WEIGHT = 0.3  # error class, error code or stack trace present
RARITY_WEIGHT = 0.3  # scaled by 1/sqrt(template frequency)
PROXIMITY_WEIGHT = 0.3  # scaled by exp(-|dt| / PROXIMITY_SCALE_S) to the first error
PROXIMITY_SCALE_S = 60.0
CORRELATION_WEIGHT = 0.3  # shares a request/trace id with an error event
REPETITION_WEIGHT = 0.1  # per doubling of occurrence_count, capped
CONFIG_KEYWORD_WEIGHT = 0.2  # mentions configuration/env/port/host problems


@dataclass(frozen=True)
class SelectionConfig:
    max_events: int = 60
    always_keep_errors: bool = True


_CONFIG_HINTS = ("environment variable", "env var", "not set", "missing", "config", "port", "host", "invalid")


def _is_error(e: NormalizedEvent) -> bool:
    return e.severity in ("ERROR", "CRITICAL")


def score_events(events: Sequence[NormalizedEvent]) -> dict[str, tuple[float, list[str]]]:
    template_freq = Counter(e.template_id for e in events if e.template_id)
    errors = [e for e in events if _is_error(e)]
    timed_errors = [e.occurred_at for e in errors if e.occurred_at is not None]
    anchor = min(timed_errors) if timed_errors else None
    error_ids = {i for e in errors for i in (e.request_id, e.trace_id) if i}

    scored: dict[str, tuple[float, list[str]]] = {}
    for e in events:
        reasons: list[str] = []
        score = SEVERITY_WEIGHT.get(e.severity or "", UNKNOWN_SEVERITY_WEIGHT)
        if e.severity in ("ERROR", "CRITICAL", "WARNING"):
            reasons.append(f"severity {e.severity}")

        if e.error_class or e.error_code or e.stack_trace:
            score += ERROR_SIGNAL_WEIGHT
            reasons.append("error class/code or stack trace")

        if e.template_id:
            freq = template_freq[e.template_id]
            score += RARITY_WEIGHT / math.sqrt(freq)
            if freq == 1:
                reasons.append("rare template")

        if anchor is not None and e.occurred_at is not None:
            dt = abs((e.occurred_at - anchor).total_seconds())
            bonus = PROXIMITY_WEIGHT * math.exp(-dt / PROXIMITY_SCALE_S)
            score += bonus
            if bonus > PROXIMITY_WEIGHT / 2:
                reasons.append("close in time to first error")

        if not _is_error(e) and ({e.request_id, e.trace_id} - {None}) & error_ids:
            score += CORRELATION_WEIGHT
            reasons.append("shares request/trace id with an error")

        if e.occurrence_count > 1:
            score += REPETITION_WEIGHT * min(math.log2(e.occurrence_count), 3)
            reasons.append(f"repeated x{e.occurrence_count}")

        lowered = trusted_text(e).lower()  # user-controlled spans cannot earn keyword credit
        if any(h in lowered for h in _CONFIG_HINTS):
            score += CONFIG_KEYWORD_WEIGHT
            reasons.append("configuration-related wording")
        if is_injection_suspected(e):
            reasons.append("contains instruction-like user-supplied text (untrusted)")
        elif e.attributes.get("untrusted_spans"):
            reasons.append("contains user-supplied text (untrusted spans masked)")

        scored[e.event_key] = (round(score, 4), reasons)
    return scored


def select_evidence(events: Sequence[NormalizedEvent], config: SelectionConfig | None = None) -> EvidenceSelection:
    config = config or SelectionConfig()
    scored = score_events(events)
    ranked = sorted(events, key=lambda e: (-scored[e.event_key][0], e.event_key))

    chosen: list[NormalizedEvent] = []
    if config.always_keep_errors:
        chosen = [e for e in ranked if _is_error(e)][: config.max_events]
    chosen_keys = {e.event_key for e in chosen}
    for e in ranked:
        if len(chosen) >= config.max_events:
            break
        if e.event_key not in chosen_keys:
            chosen.append(e)
            chosen_keys.add(e.event_key)

    chosen.sort(key=lambda e: e.event_key)
    return EvidenceSelection(
        total_events=len(events),
        selected=[
            SelectedEvidence(event_key=e.event_key, score=scored[e.event_key][0], reasons=scored[e.event_key][1])
            for e in chosen
        ],
        budget_events=config.max_events,
        truncated=len(events) > len(chosen),
    )
