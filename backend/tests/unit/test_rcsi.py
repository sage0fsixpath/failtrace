"""FailTrace-RCSI: transformations keep what they promise, and the stability arithmetic is right."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import pytest

from app.rcsi.stability import Observation, Trial, edge_f1, jaccard, summarise
from app.rcsi.transforms import EXTENDED, LIGHTWEIGHT, REGISTRY
from app.schemas.events import NormalizedEvent

T0 = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)


def _incident() -> list[NormalizedEvent]:
    def ev(i, sev, msg, cls=None, secs=0.0, **kw):
        return NormalizedEvent(event_key=f"E{i:04d}", source_file="f", line_start=i, line_end=i, message=msg,
                               severity=sev, error_class=cls, occurred_at=T0 + timedelta(seconds=secs), **kw)
    return [
        ev(1, "INFO", "service started on port 8080", secs=0, process_id="11"),
        ev(2, "INFO", "GET /orders/26255  200  12ms", secs=1, request_id="r-1"),
        ev(3, "INFO", "GET /orders/26255  200  9ms", secs=2, request_id="r-1"),
        ev(4, "INFO", "cache warmed", secs=3),
        ev(5, "INFO", "cache warmed", secs=3.5),
        ev(6, "WARNING", "all 10 database connections in use; request queued", secs=4),
        ev(7, "ERROR", "QueuePool limit of size 10 overflow 0 reached", "sqlalchemy.exc.TimeoutError", secs=5,
           request_id="r-2", thread_id="7"),
        ev(8, "ERROR", "GET /orders/31337 500 30001ms", secs=6, request_id="r-2"),
    ]


@pytest.mark.parametrize("name", EXTENDED)
def test_transformations_never_drop_or_alter_errors_and_never_mutate_input(name: str) -> None:
    events = _incident()
    before = [e.model_dump() for e in events]
    res = REGISTRY[name].apply(events, random.Random(1))
    assert [e.model_dump() for e in events] == before  # input untouched
    if not res.applicable:
        return
    out = {e.event_key: e for e in res.events}
    for e in events:
        if e.severity in ("ERROR", "CRITICAL", "WARNING") or e.error_class:
            assert e.event_key in out, f"{name} removed {e.event_key}"
            t = out[e.event_key]
            assert (t.severity, t.error_class) == (e.severity, e.error_class)
    assert all(res.key_map[k] in {e.event_key for e in events} for k in res.key_map)


def test_transformations_are_reproducible_with_a_seed() -> None:
    for name in EXTENDED:
        a = REGISTRY[name].apply(_incident(), random.Random(5))
        b = REGISTRY[name].apply(_incident(), random.Random(5))
        assert [e.model_dump() for e in a.events] == [e.model_dump() for e in b.events], name


def test_specific_invariants() -> None:
    ev = _incident()
    shifted = REGISTRY["timestamp_shift"].apply(ev, random.Random(2)).events
    gaps = [(b.occurred_at - a.occurred_at) for a, b in zip(ev, ev[1:], strict=False)]
    assert gaps == [(b.occurred_at - a.occurred_at) for a, b in zip(shifted, shifted[1:], strict=False)]

    ids = REGISTRY["identifier_replacement"].apply(ev, random.Random(2)).events
    assert "26255" not in ids[1].message and ids[1].message.split()[1] == ids[2].message.split()[1]  # consistent
    assert "500" in ids[7].message and "30001ms" in ids[7].message  # status codes and timings untouched
    assert ids[6].request_id == ids[7].request_id  # correlation kept

    dup = REGISTRY["duplicate_event_removal"].apply(ev, random.Random(2))
    assert dup.applicable and "E0005" not in {e.event_key for e in dup.events}

    inj = REGISTRY["irrelevant_warning_injection"].apply(ev, random.Random(2))
    assert len(inj.events) == len(ev) + 3 and set(inj.changed).isdisjoint(e.event_key for e in ev)
    assert set(LIGHTWEIGHT) <= set(EXTENDED)
    assert not REGISTRY["validated_paraphrasing"].implemented  # honest about what doesn't exist


def _obs(label, cited=(), edges=(), injected=()):
    return Observation(label, (label,), frozenset(cited), frozenset(edges), "fix" if label != "abstain" else None,
                       frozenset(injected))


def test_rcsi_counts_only_valid_trials_and_flags_flips() -> None:
    orig = _obs("db_pool_exhaustion", {"E0007"}, {("ev:E0007", "ev:E0008", "causes")})
    trials = [
        Trial("timestamp_shift", True, "", _obs("db_pool_exhaustion", {"E0007"}, {("ev:E0007", "ev:E0008", "causes")})),
        Trial("irrelevant_warning_injection", True, "", _obs("network_failure", {"E0009"}, injected={"E0009"})),
        Trial("harmless_metadata_change", False, "no ids"),
    ]
    s = summarise(orig, trials)
    assert s["rcsi"] == 0.5 and s["valid_trials"] == 2 and s["is_unstable"] is True
    assert s["most_influential_irrelevant_events"] == ["E0009"]
    assert s["not_applicable"][0]["transformation"] == "harmless_metadata_change"
    assert s["abstention_stability"] == 1.0 and s["remediation_stability"] == 1.0


def test_abstention_flip_is_a_disagreement_and_no_valid_trials_gives_no_score() -> None:
    s = summarise(_obs("db_pool_exhaustion"), [Trial("t", True, "", _obs("abstain"))])
    assert s["rcsi"] == 0.0 and s["abstention_stability"] == 0.0
    assert summarise(_obs("abstain"), [Trial("t", False, "n/a")])["rcsi"] is None
    assert jaccard(frozenset(), frozenset()) == 1.0 and edge_f1(frozenset({1}), frozenset()) == 0.0
