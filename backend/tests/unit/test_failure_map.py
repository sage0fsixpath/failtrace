"""Service-level failure map: statuses, observed vs inferred links, explanations."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.causal_graph.failure_map import build_failure_map
from app.schemas.diagnosis import DiagnosisOutput, Hypothesis, RootCauseCategory
from app.schemas.events import NormalizedEvent

T0 = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)


def _ev(i, svc, sev, msg, secs, rid=None):
    return NormalizedEvent(event_key=f"E{i:04d}", source_file="f1", line_start=i, line_end=i, message=msg,
                           severity=sev, service=svc, request_id=rid, occurred_at=T0 + timedelta(seconds=secs))


EVENTS = [
    _ev(1, "db", "INFO", "ready", 0),
    _ev(2, "db", "ERROR", "too many connections", 5),
    _ev(3, "api", "ERROR", "QueuePool limit reached", 6, rid="r-1"),
    _ev(4, "gateway", "ERROR", "upstream 502", 7, rid="r-1"),
    _ev(5, "cache", "INFO", "hit ratio 0.93", 8),
    _ev(6, "worker", "WARNING", "job slow", 9),
    _ev(7, None, "ERROR", "unparsed failure line", 10),
]


def _diag(category=RootCauseCategory.DB_POOL_EXHAUSTION, keys=("E0002",), abstain=False):
    return DiagnosisOutput(incident_summary="", uncertainty_level="low", abstain=abstain,
                           root_cause_hypotheses=[Hypothesis(category=category, explanation="", score=1.0,
                                                             supporting_evidence_ids=list(keys))])


def test_statuses_and_root_cause() -> None:
    m = build_failure_map(EVENTS, _diag(), {"f1": "app.log"})
    st = {n["name"]: n["status"] for n in m["nodes"]}
    assert st == {"db": "root_cause", "api": "failed", "gateway": "failed", "cache": "healthy",
                  "worker": "degraded", "app.log (no service)": "failed"}
    db = next(n for n in m["nodes"] if n["name"] == "db")
    assert db["errors"] == 1 and db["first_error_s"] == 5.0 and db["cited_evidence"] == ["E0002"]
    assert m["root_cause"]["services"] == ["svc:db"] and m["diagnosis_given"] is True


def test_root_is_where_the_cause_appears_first() -> None:
    m = build_failure_map(EVENTS, _diag(keys=("E0003", "E0002")))  # cited in api (6 s) and db (5 s)
    st = {n["name"]: n for n in m["nodes"]}
    assert st["db"]["status"] == "root_cause" and st["api"]["status"] == "failed"
    assert st["api"]["shows_root_cause_evidence"] is True
    assert "same root cause" in st["api"]["explanation"][0]


def test_links_keep_observed_and_inferred_apart() -> None:
    m = build_failure_map(EVENTS, _diag())
    by = {(e["source"], e["target"]): e for e in m["edges"]}
    shared = by[("svc:api", "svc:gateway")]
    assert shared["origin"] == "observed" and shared["kind"] == "same_request" and "r-1" in shared["note"]
    timing = by[("svc:db", "svc:api")]
    assert timing["origin"] == "inferred" and "does not prove" in timing["note"]
    assert ("svc:db", "svc:cache") not in by  # healthy services aren't linked as victims


def test_explanation_traces_back_to_the_root() -> None:
    m = build_failure_map(EVENTS, _diag())
    gw = next(n for n in m["nodes"] if n["name"] == "gateway")
    text = " ".join(gw["explanation"])
    # db → api is a timing guess either way; then the observed shared request beats a second guess
    assert "db → api" in text and "api → gateway" in text and "(observed)" in text
    assert any("Root cause" in s for s in next(n for n in m["nodes"] if n["name"] == "db")["explanation"])


def test_without_a_diagnosis_nothing_is_called_a_root_cause() -> None:
    for d in (None, _diag(abstain=True)):
        m = build_failure_map(EVENTS, d)
        assert {n["status"] for n in m["nodes"]} <= {"failing", "degraded", "healthy"}
        assert all(e["origin"] == "observed" for e in m["edges"]) and m["root_cause"] is None
