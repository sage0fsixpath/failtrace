"""FailTrace-DTM: Diagnostic Time Machine (spec section 17).

Replays an incident as an investigator would have lived it. At checkpoint t the diagnostic pipeline
sees **only** the events whose evidence had become *available* by t. It never sees later events,
labels, reports or anything derived from them. Pure functions over ``NormalizedEvent``; no
database or HTTP code.

Time model:
* ``occurred_at``: when the event happened (parsed from the log).
* ``available_at``: when an investigator could first have seen it. FailTrace-Lab records this
  per event (logs are shipped with a delay). For uploaded logs it isn't known, so it's **assumed**
  to equal ``occurred_at`` plus an optional ingest lag, and every replay says so.
* Events with no timestamp can't be placed in time. They count as available only at the final
  checkpoint, so they can never leak backwards.

Metrics (computed from the replay alone, no labels): first diagnosis, revisions, the point from
which the diagnosis stays stable, and premature diagnoses (any answer that differs from the final
one). With a known root cause (offline evaluation) also Time to Reliable Diagnosis (TRD) and time
to first correct diagnosis, measured from incident onset.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.schemas.events import NormalizedEvent

DEFAULT_MAX_CHECKPOINTS = 6
_INFORMATIVE = {"ERROR", "CRITICAL"}


@dataclass(frozen=True)
class TimedEvent:
    event: NormalizedEvent
    available_at: datetime | None  # None: undated, available only at the end
    source: str  # "recorded" | "assumed_from_occurrence" | "undated"


@dataclass(frozen=True)
class StepOutcome:
    """What the pipeline concluded on one prefix."""

    diagnosis: str | None  # category given, None when abstained or withheld
    top_ranked: str | None  # best candidate even when not given
    reliability: float | None = None
    accepted: bool | None = None
    cited: tuple[str, ...] = ()
    detail: dict = field(default_factory=dict)  # serialisable pipeline output (for the UI)


@dataclass(frozen=True)
class ReplayStep:
    sequence: int
    cutoff: datetime | None  # None for the final "all evidence" step when it has no time
    visible: tuple[str, ...]  # event keys available at the cutoff
    arrived: tuple[str, ...]  # keys that became available since the previous checkpoint
    outcome: StepOutcome


@dataclass(frozen=True)
class Replay:
    steps: tuple[ReplayStep, ...]
    assumptions: tuple[str, ...]

    @property
    def final(self) -> str | None:
        return self.steps[-1].outcome.diagnosis if self.steps else None

    def metrics(self, onset: datetime | None = None, gold: str | None = None) -> dict:
        """Label-free metrics, plus TRD and first-correct time when ``gold`` (the true cause) is given.

        ``gold`` is used only here, after the replay has run. The pipeline never sees it.
        """
        diags = [s.outcome.diagnosis for s in self.steps]
        given = [i for i, d in enumerate(diags) if d is not None]
        revisions = [i for i in range(1, len(diags))
                     if diags[i] is not None and diags[i - 1] is not None and diags[i] != diags[i - 1]]
        final = self.final
        stable_from = None
        if final is not None:
            stable_from = len(diags) - 1
            while stable_from > 0 and diags[stable_from - 1] == final:
                stable_from -= 1
        premature = [i for i in given if diags[i] != final]

        def at(i: int | None) -> dict | None:
            if i is None:
                return None
            cut = self.steps[i].cutoff
            since = (cut - onset).total_seconds() if cut is not None and onset is not None else None
            return {"step": i, "cutoff": cut.isoformat() if cut else None, "seconds_after_onset": since}

        out = {
            "checkpoints": len(self.steps),
            "final_diagnosis": final,
            "first_diagnosis": at(given[0] if given else None),
            "stable_from": at(stable_from),
            "revision_count": len(revisions),
            "revisions": [{"step": i, "from": diags[i - 1], "to": diags[i],
                           "trigger_event_keys": list(self.steps[i].arrived)} for i in revisions],
            "premature_steps": premature,
            "premature_diagnosis_rate": len(premature) / len(given) if given else 0.0,
            "abstained_steps": [i for i, d in enumerate(diags) if d is None],
        }
        if gold is not None:
            correct = [d == gold for d in diags]
            first_correct = next((i for i, c in enumerate(correct) if c), None)
            reliable = None  # earliest correct step that stays correct to the end (persistence)
            if correct and correct[-1]:
                reliable = len(correct) - 1
                while reliable > 0 and correct[reliable - 1]:
                    reliable -= 1
            out["first_correct"] = at(first_correct)
            out["time_to_reliable_diagnosis"] = at(reliable)
            out["wrong_diagnosis_steps"] = [i for i in given if diags[i] != gold]
        return out


def availability_index(events: Sequence[NormalizedEvent], recorded: dict[str, datetime] | None = None,
                       ingest_lag: timedelta = timedelta(0)) -> tuple[list[TimedEvent], tuple[str, ...]]:
    """When each event became available, and the assumptions that went into it."""
    recorded = recorded or {}
    timed, assumed, undated = [], 0, 0
    for e in events:
        if e.event_key in recorded:
            timed.append(TimedEvent(e, recorded[e.event_key], "recorded"))
        elif e.occurred_at is not None:
            timed.append(TimedEvent(e, e.occurred_at + ingest_lag, "assumed_from_occurrence"))
            assumed += 1
        else:
            timed.append(TimedEvent(e, None, "undated"))
            undated += 1
    notes = []
    if assumed:
        lag = f" plus {ingest_lag.total_seconds():g}s ingest lag" if ingest_lag else ""
        notes.append(f"{assumed} event(s) have no recorded availability time; assumed available when they "
                     f"occurred{lag}. Real log shipping usually adds delay, so this replay may be optimistic.")
    if undated:
        notes.append(f"{undated} event(s) have no timestamp and are treated as available only at the final "
                     "checkpoint.")
    return timed, tuple(notes)


def choose_checkpoints(timed: Sequence[TimedEvent], max_checkpoints: int = DEFAULT_MAX_CHECKPOINTS) -> list[datetime]:
    """Cutoffs where diagnostic information arrives: each new error-level event's availability time.

    Capped at ``max_checkpoints`` (evenly thinned, always keeping the first and last). The final
    checkpoint is the last availability time, so it sees every dated event.
    """
    dated = sorted({t.available_at for t in timed if t.available_at is not None})
    if not dated:
        return []
    informative = sorted({t.available_at for t in timed
                          if t.available_at is not None and (t.event.severity or "").upper() in _INFORMATIVE})
    cands = sorted({*informative, dated[-1]})
    if len(cands) <= max_checkpoints:
        return cands
    n = max(2, max_checkpoints)
    idx = sorted({round(i * (len(cands) - 1) / (n - 1)) for i in range(n)})
    return [cands[i] for i in idx]


def replay(timed: Sequence[TimedEvent], run: Callable[[list[NormalizedEvent]], StepOutcome],
           checkpoints: Sequence[datetime], assumptions: Sequence[str] = ()) -> Replay:
    """Run ``run`` on each availability prefix. ``run`` receives copies of the visible events only."""
    steps: list[ReplayStep] = []
    seen: set[str] = set()
    has_undated = any(t.available_at is None for t in timed)
    cuts: list[datetime | None] = list(checkpoints)
    if has_undated or not cuts:
        cuts.append(None)  # final step with every event, undated included
    for seq, cut in enumerate(cuts):
        if cut is None:
            visible = list(timed)
        else:
            visible = [t for t in timed if t.available_at is not None and t.available_at <= cut]
        keys = tuple(t.event.event_key for t in visible)
        arrived = tuple(k for k in keys if k not in seen)
        seen.update(keys)
        if not visible:
            outcome = StepOutcome(diagnosis=None, top_ranked=None, detail={"note": "no evidence available yet"})
        else:
            outcome = run([t.event.model_copy(deep=True) for t in visible])
        steps.append(ReplayStep(seq, cut, keys, arrived, outcome))
    return Replay(tuple(steps), tuple(assumptions))
