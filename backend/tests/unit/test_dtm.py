"""FailTrace-DTM: availability, checkpoints, temporal isolation and metrics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.dtm.replay import StepOutcome, availability_index, choose_checkpoints, replay
from app.schemas.events import NormalizedEvent

T0 = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)


def _ev(i: int, secs: float | None, sev: str = "ERROR", msg: str = "x") -> NormalizedEvent:
    return NormalizedEvent(event_key=f"E{i:04d}", source_file="f", line_start=i, line_end=i, message=msg,
                           severity=sev, occurred_at=None if secs is None else T0 + timedelta(seconds=secs))


def test_pipeline_never_sees_events_from_the_future() -> None:
    events = [_ev(1, 0, "INFO"), _ev(2, 10), _ev(3, 20), _ev(4, 30), _ev(5, None)]
    recorded = {"E0003": T0 + timedelta(seconds=45)}  # occurred at 20 s but shipped late
    timed, notes = availability_index(events, recorded)
    by_key = {t.event.event_key: t.available_at for t in timed}
    seen_cutoffs = []

    def spy(visible: list[NormalizedEvent]) -> StepOutcome:
        cutoff = checkpoints[len(seen_cutoffs)] if len(seen_cutoffs) < len(checkpoints) else None
        for e in visible:
            if cutoff is not None:
                assert by_key[e.event_key] is not None and by_key[e.event_key] <= cutoff, (e.event_key, cutoff)
        seen_cutoffs.append(cutoff)
        return StepOutcome(diagnosis=None, top_ranked=None)

    checkpoints = choose_checkpoints(timed)
    r = replay(timed, spy, checkpoints, notes)
    assert "E0003" not in r.steps[checkpoints.index(T0 + timedelta(seconds=30))].visible  # late arrival held back
    assert "E0005" not in r.steps[-2].visible and "E0005" in r.steps[-1].visible  # undated only at the end
    assert any("assumed available" in n for n in notes) and any("no timestamp" in n for n in notes)


def test_pipeline_gets_copies_it_cannot_corrupt() -> None:
    timed, _ = availability_index([_ev(1, 0), _ev(2, 5)])

    def vandal(visible):
        for e in visible:
            e.message = "tampered"
        return StepOutcome(diagnosis="x", top_ranked="x")

    replay(timed, vandal, choose_checkpoints(timed))
    assert all(t.event.message == "x" for t in timed)


def test_checkpoints_are_capped_and_keep_first_and_last() -> None:
    timed, _ = availability_index([_ev(i, i * 10) for i in range(1, 21)])
    cps = choose_checkpoints(timed, max_checkpoints=5)
    assert len(cps) == 5 and cps[0] == T0 + timedelta(seconds=10) and cps[-1] == T0 + timedelta(seconds=200)


def test_metrics_revisions_stability_premature_and_trd() -> None:
    timed, _ = availability_index([_ev(i, i * 10) for i in range(1, 6)])
    answers = iter([None, "request_timeout", "db_pool_exhaustion", "db_pool_exhaustion", "db_pool_exhaustion"])
    r = replay(timed, lambda _v: StepOutcome(diagnosis=(d := next(answers)), top_ranked=d), choose_checkpoints(timed))
    m = r.metrics(onset=T0, gold="db_pool_exhaustion")
    assert m["final_diagnosis"] == "db_pool_exhaustion"
    assert m["first_diagnosis"]["step"] == 1 and m["revision_count"] == 1
    assert m["revisions"][0]["trigger_event_keys"] == ["E0003"]  # what arrived when the answer changed
    assert m["stable_from"]["step"] == 2 and m["stable_from"]["seconds_after_onset"] == 30.0
    assert m["premature_steps"] == [1] and m["premature_diagnosis_rate"] == 0.25
    assert m["time_to_reliable_diagnosis"]["seconds_after_onset"] == 30.0
    assert m["wrong_diagnosis_steps"] == [1]


def test_no_reliable_diagnosis_when_final_answer_is_wrong() -> None:
    timed, _ = availability_index([_ev(1, 0), _ev(2, 10)])
    answers = iter(["db_pool_exhaustion", "request_timeout"])
    r = replay(timed, lambda _v: StepOutcome(diagnosis=next(answers), top_ranked=None), choose_checkpoints(timed))
    m = r.metrics(onset=T0, gold="db_pool_exhaustion")
    assert m["first_correct"]["step"] == 0 and m["time_to_reliable_diagnosis"] is None
