"""Information-removing transformations (roadmap 2.4) remove what they say and stay out of RCSI."""

from __future__ import annotations

import random

from app.rcsi.transforms import EXTENDED, REGISTRY, REMOVALS, is_fault_evidence
from app.schemas.events import NormalizedEvent


def _events() -> list[NormalizedEvent]:
    def ev(i, sev, msg, cls=None, trace=None):
        return NormalizedEvent(event_key=f"E{i:04d}", source_file="f", line_start=i, line_end=i, message=msg,
                               severity=sev, error_class=cls, stack_trace=trace, template=msg)
    return [
        ev(1, "INFO", "service started"), ev(2, "WARNING", "pool nearly full"), ev(3, "ERROR", "request failed"),
        ev(4, "ERROR", "db error: sqlalchemy.exc.TimeoutError: QueuePool limit reached", "sqlalchemy.exc.TimeoutError",
           "Traceback ... QueuePool limit reached"),
        ev(5, "INFO", "caught KeyError: 'region'", "KeyError"), ev(6, "INFO", "heartbeat ok"),
    ]


def test_removals_never_enter_the_stability_score() -> None:
    assert not set(REMOVALS) & (set(REGISTRY) | set(EXTENDED))
    assert not any(t.preserves_label for t in REMOVALS.values())


def test_fault_evidence_removal_is_nested_and_keeps_context() -> None:
    events, previous = _events(), set()
    before = [e.model_dump() for e in events]
    for pct, left in ((25, 3), (50, 2), (75, 1), (100, 0)):
        res = REMOVALS[f"fault_evidence_removal_{pct}"].apply(events, random.Random(3))
        kept = {e.event_key for e in res.events}
        gone = {e.event_key for e in events} - kept
        assert previous <= gone and {"E0001", "E0006"} <= kept and sum(map(is_fault_evidence, res.events)) == left
        previous = gone
    assert [e.model_dump() for e in events] == before  # input untouched
    quiet = [e for e in events if not is_fault_evidence(e)]
    assert not REMOVALS["fault_evidence_removal_50"].apply(quiet, random.Random(3)).applicable


def test_exception_detail_removal_leaves_no_trace_of_the_exception() -> None:
    res = REMOVALS["exception_detail_removal"].apply(_events(), random.Random(0))
    assert len(res.events) == 6 and res.changed == ["E0004", "E0005"]
    assert res.events[3].message == "db error" and res.events[4].message == "caught"
    assert not any("QueuePool" in str(e.model_dump()) or e.error_class for e in res.events)
