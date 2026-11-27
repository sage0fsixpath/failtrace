"""Deterministic rule-based diagnostic baseline (FailTrace-Bench baseline #1).

It implements the same ``DiagnosticModel`` interface as the future FailTrace-SLM, so the whole
pipeline (selection, verification, persistence, UI) is exercised without a language model. It is
always labelled as a baseline and never presented as the fine-tuned model.

Uploaded text is only ever regex-matched, so instructions embedded in logs cannot steer it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.events.untrusted import trusted_text
from app.inference.base import DiagnosisRequest
from app.inference.rules import RULES, CategoryRule
from app.schemas.diagnosis import (
    CATEGORY_LABELS,
    CausalEdgeClaim,
    DiagnosisOutput,
    EvidenceRequestSuggestion,
    Hypothesis,
    RemediationSuggestion,
)
from app.schemas.events import NormalizedEvent

MIN_SCORE_TO_DIAGNOSE = 1.0  # below this the baseline abstains
MIN_SCORE_TO_LIST = 0.4  # weaker categories are not listed as hypotheses
MAX_HYPOTHESES = 4
SYMPTOM_DISCOUNT = 0.6  # applied to symptom categories when a non-symptom cause is present
AMBIGUITY_RATIO = 0.8  # second/top score at or above this => high uncertainty
CONTRADICTION_PENALTY = 0.5
MAX_CHAIN_EDGES = 12

# Suggested when no known pattern matched at all.
GENERIC_MISSING_EVIDENCE = (
    "The complete error output of the failing component, including any stack trace",
    "Logs from the services and databases the failing component depends on, for the same time window",
    "Recent changes around the failure time (deploys, configuration or dependency updates)",
)

_SEVERITY_FACTOR ={"CRITICAL": 1.0, "ERROR": 1.0, "WARNING": 0.8}


# v0.2: the application itself says the error was handled and nothing is broken. Such events can't
# support any root cause. Retry wording ("retrying", "will retry") is deliberately *not* here, because
# real failures retry too ("connection refused, retrying in 5s").
_HANDLED_BENIGNLY = re.compile(
    r"(?i)\boptional\b|\bfall ?back\b|continuing without|sent without it|using (?:the )?defaults?\b|"
    r"defaulting\b|\bignoring\b|\bskipp(?:ing|ed)\b|feature disabled"
)


def handled_benignly(e: NormalizedEvent) -> bool:
    return bool(_HANDLED_BENIGNLY.search(trusted_text(e)))


def _event_text(e: NormalizedEvent) -> str:
    # Only trusted text is matched: user-controlled spans (user-agents, comments, field values) and
    # instruction-like messages can never trigger a rule. Errors the application reports as handled
    # (optional module missing, fallback used) match nothing.
    if handled_benignly(e):
        return ""
    return " ".join(p for p in (trusted_text(e), e.error_class, e.error_code, e.stack_trace) if p)


@dataclass
class _CategoryMatch:
    rule: CategoryRule
    score: float = 0.0
    supporting: list[NormalizedEvent] = field(default_factory=list)
    contradicting: list[NormalizedEvent] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)


def _sort_key(e: NormalizedEvent) -> tuple[int, str]:
    # Events without timestamps keep source order (event key) after timed ones are compared.
    return (0, e.occurred_at.isoformat()) if e.occurred_at else (1, e.event_key)


def _match_rule(rule: CategoryRule, events: Sequence[NormalizedEvent], texts: dict[str, str]) -> _CategoryMatch:
    match = _CategoryMatch(rule)
    supporting: dict[str, NormalizedEvent] = {}
    for signal in rule.signals:
        hits = [
            e
            for e in events
            if signal.pattern.search(texts[e.event_key])
            and (signal.requires is None or signal.requires.search(texts[e.event_key]))
        ]
        if not hits:
            continue
        best = max(_SEVERITY_FACTOR.get(e.severity or "", 0.6) for e in hits)
        extra = min(len(hits) - 1 + sum(min(e.occurrence_count - 1, 2) for e in hits) * 0.5, 3)
        match.score += signal.weight * best + 0.1 * extra
        match.labels.append(signal.label)
        for e in hits:
            supporting[e.event_key] = e
    match.supporting = sorted(supporting.values(), key=lambda e: e.event_key)

    if match.supporting and rule.contradictions:
        first = min(match.supporting, key=_sort_key)
        for c in rule.contradictions:
            for e in events:
                if e.event_key in supporting or not c.pattern.search(texts[e.event_key]):
                    continue
                if c.only_after_support and not (
                    e.occurred_at and first.occurred_at and e.occurred_at > first.occurred_at
                ):
                    continue
                match.contradicting.append(e)
        match.score = max(0.0, match.score - CONTRADICTION_PENALTY * len(match.contradicting))
    return match


def _services(events: Sequence[NormalizedEvent]) -> list[str]:
    return sorted({e.service for e in events if e.service})


def _failure_chain(root: Sequence[NormalizedEvent], effects: Sequence[NormalizedEvent]) -> list[CausalEdgeClaim]:
    """Observed edges record temporal order / shared request ids; causal edges are marked inferred."""
    edges: list[CausalEdgeClaim] = []
    ordered_root = sorted(root, key=_sort_key)
    for a, b in zip(ordered_root, ordered_root[1:], strict=False):
        edges.append(
            CausalEdgeClaim(
                source=a.event_key,
                target=b.event_key,
                relationship="precedes",
                evidence_ids=[a.event_key, b.event_key],
                origin="observed",
            )
        )
    if not ordered_root:
        return edges
    origin = ordered_root[0]
    root_ids = {i for e in ordered_root for i in (e.request_id, e.trace_id) if i}
    for effect in sorted(effects, key=_sort_key):
        if origin.occurred_at and effect.occurred_at and effect.occurred_at < origin.occurred_at:
            continue  # an effect cannot precede its proposed cause
        shared = root_ids & ({effect.request_id, effect.trace_id} - {None})
        if shared:
            src = next(e for e in ordered_root if {e.request_id, e.trace_id} & shared)
            edges.append(
                CausalEdgeClaim(
                    source=src.event_key,
                    target=effect.event_key,
                    relationship="same_request",
                    evidence_ids=[src.event_key, effect.event_key],
                    origin="observed",
                )
            )
        edges.append(
            CausalEdgeClaim(
                source=origin.event_key,
                target=effect.event_key,
                relationship="causes",
                evidence_ids=[origin.event_key, effect.event_key],
                origin="inferred",
            )
        )
    return edges[:MAX_CHAIN_EDGES]


class RuleBasedDiagnoser:
    name = "rule-based-baseline"
    # 0.1.1: matches trusted text only (untrusted-input masking)
    # 0.2.0: errors the application reports as handled (optional/fallback/defaults/ignored) support nothing
    version = "0.2.0"
    is_baseline = True

    def diagnose(self, request: DiagnosisRequest) -> DiagnosisOutput:
        events = request.events
        texts = {e.event_key: _event_text(e) for e in events}
        matches = [_match_rule(rule, events, texts) for rule in RULES]
        matches = [m for m in matches if m.supporting]

        if any(not m.rule.symptom and m.score >= MIN_SCORE_TO_DIAGNOSE for m in matches):
            for m in matches:
                if m.rule.symptom:
                    m.score *= SYMPTOM_DISCOUNT
        matches.sort(key=lambda m: (-m.score, m.rule.category.value))
        listed = [m for m in matches if m.score >= MIN_SCORE_TO_LIST][:MAX_HYPOTHESES]

        errors = [e for e in events if e.severity in ("ERROR", "CRITICAL")]
        observed = [
            f"{e.event_key} [{e.service or 'unknown service'}] {e.severity}: {e.message[:160]}"
            + (f" (x{e.occurrence_count})" if e.occurrence_count > 1 else "")
            for e in sorted(errors, key=_sort_key)[:8]
        ]
        limitations = [
            "Rule-based baseline: regex pattern matching over selected log events, no semantic reasoning.",
            "Scores are uncalibrated ranking scores, not probabilities.",
            "Causal edges marked 'inferred' are hypotheses; temporal order alone does not prove causation.",
        ]
        if any(e.timezone_assumed for e in events):
            limitations.append("Some timestamps had no timezone (UTC assumed); cross-source ordering may be off.")

        top = listed[0] if listed else None
        abstain = top is None or top.score < MIN_SCORE_TO_DIAGNOSE

        hypotheses = [
            Hypothesis(
                category=m.rule.category,
                explanation=f"{m.rule.explanation} Signals: {'; '.join(m.labels)}.",
                score=round(m.score, 3),
                supporting_evidence_ids=[e.event_key for e in m.supporting],
                contradictory_evidence_ids=[e.event_key for e in m.contradicting],
                alternative_explanations=[CATEGORY_LABELS[c] for c in m.rule.alternatives],
                missing_information=list(m.rule.missing_information),
                verification_requirements=list(m.rule.verification),
                affected_services=_services(m.supporting),
            )
            for m in listed
        ]

        if abstain:
            uncertainty = "high"
        elif len(listed) > 1 and listed[1].score >= AMBIGUITY_RATIO * top.score:  # type: ignore[union-attr]
            uncertainty = "high"
        elif top.contradicting or len(top.supporting) < 2:  # type: ignore[union-attr]
            uncertainty = "medium"
        else:
            uncertainty = "low"

        chain: list[CausalEdgeClaim] = []
        fixes: list[RemediationSuggestion] = []
        requests: list[EvidenceRequestSuggestion] = []
        if top is not None:
            effect_keys = {e.event_key for m in matches if m.rule.symptom and m is not top for e in m.supporting}
            effect_keys |= {e.event_key for e in errors}
            effects = [e for e in events if e.event_key in effect_keys - {s.event_key for s in top.supporting}]
            chain = [] if abstain else _failure_chain(top.supporting, effects)
            for m in listed[:2]:
                requests += [
                    EvidenceRequestSuggestion(artifact_type=a, description=d) for a, d in m.rule.evidence_requests
                ]
            if not abstain and top.rule.remediation:
                key, title, steps = top.rule.remediation
                fixes.append(RemediationSuggestion(template_key=key, title=title, steps=list(steps)))

        if not errors:
            summary = f"{len(events)} events reviewed; no error-level events were found."
        else:
            timed = [e.occurred_at for e in errors if e.occurred_at]
            window = f" between {min(timed):%H:%M:%S} and {max(timed):%H:%M:%S} UTC" if timed else ""
            summary = (
                f"{len(errors)} error-level event{'s' if len(errors) != 1 else ''} across "
                f"{', '.join(_services(errors)) or 'unidentified services'}{window}."
            )
        if abstain:
            summary += " The evidence does not match any known failure pattern strongly enough to diagnose."
        else:
            summary += f" Most supported hypothesis: {CATEGORY_LABELS[top.rule.category]}."  # type: ignore[union-attr]

        support_ids = sorted({k for h in hypotheses[:1] for k in h.supporting_evidence_ids})
        return DiagnosisOutput(
            incident_summary=summary,
            observed_facts=observed,
            root_cause_hypotheses=hypotheses,
            supporting_evidence_ids=support_ids,
            contradictory_evidence_ids=sorted({k for h in hypotheses[:1] for k in h.contradictory_evidence_ids}),
            failure_chain=chain,
            affected_services=_services([e for e in events if e.event_key in support_ids] + errors),
            missing_evidence=(
                list(dict.fromkeys(i for h in hypotheses[:2] for i in h.missing_information))
                or list(GENERIC_MISSING_EVIDENCE)
            ),
            recommended_evidence_requests=requests,
            recommended_fixes=fixes,
            verification_steps=list(hypotheses[0].verification_requirements) if hypotheses and not abstain else [],
            uncertainty_level=uncertainty,
            abstain=abstain,
            limitations=limitations,
        )
