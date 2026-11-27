"""DTM replays (and, later, RCSI stress tests) of an incident, persisted as investigations.

Each study is an ``Investigation`` row with its own ``mode`` ("replay", "stress"), so it gets the
same state machine, background execution, failure handling and audit trail as a diagnosis. It
never changes the incident's main diagnosis.
"""

from __future__ import annotations

import random
import time
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.causal_graph.builder import normalized_edges
from app.controller.investigation import TERMINAL, _advance, incident_context
from app.controller.pipeline import PipelineOutput, diagnose_events
from app.database.models import (
    HypothesisRevision,
    Incident,
    Investigation,
    InvestigationState,
    PerturbationTrial,
    ReplayCheckpoint,
    StabilityEvaluation,
)
from app.dtm.replay import DEFAULT_MAX_CHECKPOINTS, StepOutcome, availability_index, choose_checkpoints, replay
from app.inference.base import DiagnosticModel
from app.rcsi.stability import ABSTAIN, Observation, Trial, edge_f1, jaccard, summarise
from app.rcsi.transforms import LIGHTWEIGHT, REGISTRY

MODE_REPLAY = "replay"
MODE_STRESS = "stress"
STRESS_SEED = 20261127  # fixed, so a stress test is reproducible


def _map_node(node_id: str, key_map: dict[str, str]) -> str:
    if node_id.startswith("ev:"):
        key = node_id[3:]
        return f"ev:{key_map.get(key, '+' + key)}"  # '+' marks an event that doesn't exist in the original
    return node_id


def observation(out: PipelineOutput, key_map: dict[str, str]) -> Observation:
    """A pipeline run with every event key mapped back to the original incident's keys."""
    hyps = out.diagnosis.root_cause_hypotheses
    cited = hyps[0].supporting_evidence_ids if hyps and not out.diagnosis.abstain else []
    return Observation(
        label=out.top_category or ABSTAIN,
        ranked=tuple(h.category.value for h in hyps),
        cited=frozenset(key_map[k] for k in cited if k in key_map),
        edges=frozenset((_map_node(s, key_map), _map_node(t, key_map), r) for s, t, r in normalized_edges(out.graph)),
        remediation=out.diagnosis.recommended_fixes[0].template_key if out.diagnosis.recommended_fixes else None,
        injected_cited=frozenset(k for k in cited if k not in key_map),
    )


def execute_stress(db: Session, inv: Investigation, incident: Incident, model: DiagnosticModel,
                   transformations: tuple[str, ...] = LIGHTWEIGHT) -> Investigation:
    started = time.perf_counter()
    inv.started_at = datetime.now(UTC)
    db.commit()
    try:
        _advance(db, inv, InvestigationState.SELECTING_EVIDENCE)
        events, ctx = incident_context(db, incident, model)
        _advance(db, inv, InvestigationState.GENERATING_HYPOTHESES)
        base = diagnose_events(events, ctx)
        original = observation(base, {e.event_key: e.event_key for e in events})
        trials, calls = [], 1
        for i, name in enumerate(transformations):
            t = REGISTRY[name]
            res = t.apply(events, random.Random(STRESS_SEED + i))  # noqa: S311 - reproducibility, not security
            if not res.applicable:
                trials.append(Trial(name, False, res.note))
                continue
            out = diagnose_events(res.events, ctx)
            calls += 1
            trials.append(Trial(name, True, res.note, observation(out, res.key_map),
                                {"changed": res.changed[:50], "top_ranked": out.top_ranked}))
        inv.model_calls += calls

        _advance(db, inv, InvestigationState.VERIFYING_EVIDENCE)
        summary = summarise(original, trials)
        for t in trials:
            o = t.observation
            db.add(PerturbationTrial(
                investigation_id=inv.id, transformation=t.transformation, parameters={"note": t.note},
                valid=t.applicable, top_category=o.label if o else None,
                agrees_with_original=(o.label == original.label) if o else None,
                evidence_jaccard=jaccard(original.cited, o.cited) if o else None,
                graph_edge_f1=edge_f1(original.edges, o.edges) if o else None,
                diagnosis={"ranked": list(o.ranked), "cited": sorted(o.cited), **t.extra} if o else {}))
        if summary["rcsi"] is not None:
            db.add(StabilityEvaluation(
                investigation_id=inv.id, rcsi=summary["rcsi"], valid_trials=summary["valid_trials"],
                evidence_stability=summary["evidence_stability"], graph_stability=summary["graph_stability"],
                remediation_stability=summary["remediation_stability"],
                abstention_stability=summary["abstention_stability"], is_unstable=summary["is_unstable"]))
        inv.result = {
            "kind": MODE_STRESS, "backend": model.name, "model_version": model.version,
            "is_baseline": model.is_baseline, "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "seed": STRESS_SEED,
            "original": {"label": original.label, "ranked": list(original.ranked), "cited": sorted(original.cited),
                         "remediation": original.remediation},
            "transformations": [{"name": REGISTRY[n].name, "description": REGISTRY[n].description,
                                 "preconditions": REGISTRY[n].preconditions, "invariants": REGISTRY[n].invariants,
                                 "failure_cases": REGISTRY[n].failure_cases} for n in transformations],
            **summary,
        }
        inv.abstained = original.label == ABSTAIN
        _advance(db, inv, InvestigationState.COMPLETED)
    except Exception as exc:  # recorded on the row
        db.rollback()
        inv = db.get(Investigation, inv.id) or inv
        if inv.state not in TERMINAL:
            inv.state = InvestigationState.FAILED
        inv.error = f"{type(exc).__name__}: {exc}"[:2000]
        inv.finished_at = datetime.now(UTC)
        db.commit()
    return inv


def step_outcome(out: PipelineOutput) -> StepOutcome:
    hyps = out.diagnosis.root_cause_hypotheses
    statuses = {h.category: h.status for h in out.verification.hypotheses}
    return StepOutcome(
        diagnosis=out.top_category,
        top_ranked=out.top_ranked,
        reliability=out.assessment.probability if out.assessment else None,
        accepted=out.assessment.accepted if out.assessment else None,
        cited=tuple(hyps[0].supporting_evidence_ids) if hyps else (),
        detail={
            "abstain": out.diagnosis.abstain,
            "uncertainty": out.diagnosis.uncertainty_level,
            "hypotheses": [{"category": h.category.value, "score": h.score,
                            "status": statuses.get(h.category, "unverified"),
                            "evidence": h.supporting_evidence_ids} for h in hyps[:4]],
            "selected_events": len(out.selected),
        },
    )


def execute_replay(db: Session, inv: Investigation, incident: Incident, model: DiagnosticModel,
                   max_checkpoints: int = DEFAULT_MAX_CHECKPOINTS) -> Investigation:
    started = time.perf_counter()
    inv.started_at = datetime.now(UTC)
    db.commit()
    try:
        _advance(db, inv, InvestigationState.SELECTING_EVIDENCE)
        events, ctx = incident_context(db, incident, model)
        timed, notes = availability_index(events)
        checkpoints = choose_checkpoints(timed, max_checkpoints)

        _advance(db, inv, InvestigationState.GENERATING_HYPOTHESES)
        calls = 0

        def run(visible):
            nonlocal calls
            calls += 1
            return step_outcome(diagnose_events(visible, ctx))

        result = replay(timed, run, checkpoints, notes)
        inv.model_calls += calls

        _advance(db, inv, InvestigationState.VERIFYING_EVIDENCE)
        errors = [e.occurred_at for e in events if e.occurred_at and (e.severity or "") in ("ERROR", "CRITICAL")]
        onset = min(errors) if errors else None  # label-free: first error-level event
        metrics = result.metrics(onset=onset)
        rows = []
        for s in result.steps:
            row = ReplayCheckpoint(investigation_id=inv.id, sequence=s.sequence,
                                   # the undated final step is stored at the last dated cutoff
                                   cutoff_at=s.cutoff or (checkpoints[-1] if checkpoints else datetime.now(UTC)),
                                   visible_event_count=len(s.visible),
                                   top_category=s.outcome.diagnosis, reliability=s.outcome.reliability,
                                   abstained=s.outcome.diagnosis is None,
                                   diagnosis={**s.outcome.detail, "top_ranked": s.outcome.top_ranked,
                                              "cited": list(s.outcome.cited), "arrived": list(s.arrived),
                                              "accepted": s.outcome.accepted})
            db.add(row)
            rows.append(row)
        db.flush()
        for rev in metrics["revisions"]:
            db.add(HypothesisRevision(investigation_id=inv.id, checkpoint_id=rows[rev["step"]].id,
                                      from_category=rev["from"], to_category=rev["to"],
                                      trigger_event_keys=rev["trigger_event_keys"]))
        inv.result = {
            "kind": MODE_REPLAY, "backend": model.name, "model_version": model.version,
            "is_baseline": model.is_baseline, "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "onset": onset.isoformat() if onset else None, "onset_definition": "first error-level event",
            "assumptions": list(result.assumptions), "metrics": metrics,
            "steps": [{"sequence": s.sequence, "cutoff": s.cutoff.isoformat() if s.cutoff else None,
                       "visible": len(s.visible), "arrived": list(s.arrived), "diagnosis": s.outcome.diagnosis,
                       "top_ranked": s.outcome.top_ranked, "reliability": s.outcome.reliability,
                       "accepted": s.outcome.accepted, "cited": list(s.outcome.cited), **s.outcome.detail}
                      for s in result.steps],
        }
        inv.abstained = result.final is None
        _advance(db, inv, InvestigationState.COMPLETED)
    except Exception as exc:  # recorded on the row
        db.rollback()
        inv = db.get(Investigation, inv.id) or inv
        if inv.state not in TERMINAL:
            inv.state = InvestigationState.FAILED
        inv.error = f"{type(exc).__name__}: {exc}"[:2000]
        inv.finished_at = datetime.now(UTC)
        db.commit()
    return inv
