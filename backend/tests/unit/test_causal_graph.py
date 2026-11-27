from __future__ import annotations

import xml.etree.ElementTree as ET  # noqa: S405 - parsing our own generated output
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.causal_graph.builder import build_graph, normalized_edges, to_graphml, to_schema
from app.evidence.verifier import verify_diagnosis
from app.inference.base import DiagnosisRequest
from app.inference.rule_based import RuleBasedDiagnoser
from app.ingestion.pipeline import process_upload
from app.schemas.diagnosis import CausalEdgeClaim, DiagnosisOutput, Hypothesis, RootCauseCategory
from app.schemas.events import NormalizedEvent

SAMPLE = Path(__file__).resolve().parents[3] / "datasets" / "samples" / "pool-exhaustion-compose.log"
T0 = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)


def _sample_graph():
    p = process_upload("s.log", SAMPLE.read_bytes(), max_bytes=10**6)
    out, _ = verify_diagnosis(RuleBasedDiagnoser().diagnose(DiagnosisRequest("t", p.events)), p.events, {"s.log": 99})
    return to_schema(build_graph(out, p.events))


def _ev(key: str, msg: str, dt: float, service: str = "api") -> NormalizedEvent:
    return NormalizedEvent(event_key=key, source_file="f", line_start=1, line_end=1, message=msg, severity="ERROR",
                           service=service, occurred_at=T0 + timedelta(seconds=dt))


def test_sample_graph_structure() -> None:
    g = _sample_graph()
    nodes = {n.id: n for n in g.nodes}
    assert nodes["hyp:db_pool_exhaustion"].primary is True
    assert nodes["hyp:request_timeout"].primary is False
    assert nodes["ev:E0007"].kind == "failure" and nodes["ev:E0009"].kind == "failure"  # cascading effects
    assert nodes["ev:E0004"].kind == "event"
    assert {"svc:api", "svc:db", "svc:gateway"} <= nodes.keys()
    assert g.is_acyclic


def test_edge_origins_are_never_upgraded() -> None:
    g = _sample_graph()
    by_rel = {}
    for e in g.edges:
        by_rel.setdefault(e.relationship, set()).add(e.origin)
    assert by_rel["causes"] == {"inferred"}
    assert by_rel["supported_by"] == {"inferred"}
    assert by_rel["precedes"] == {"observed"}
    assert by_rel["same_request"] == {"observed"}
    assert by_rel["occurred_in"] == {"observed"}


def test_layout_flows_left_to_right() -> None:
    g = _sample_graph()
    layer = {n.id: n.layer for n in g.nodes}
    for e in g.edges:
        if e.relationship in ("causes", "precedes", "same_request", "supported_by", "occurred_in"):
            assert layer[e.source] < layer[e.target], e.id
    positions = [(n.layer, n.row) for n in g.nodes]
    assert len(positions) == len(set(positions))  # no overlapping nodes


def test_multiple_independent_root_causes_are_not_merged() -> None:
    events = [_ev("E0001", "password authentication failed", 0, "api"),
              _ev("E0002", "MemoryError", 5, "worker")]
    diagnosis = DiagnosisOutput(
        incident_summary="s", uncertainty_level="high",
        root_cause_hypotheses=[
            Hypothesis(category=RootCauseCategory.DB_AUTH_FAILURE, explanation="a", score=1.6,
                       supporting_evidence_ids=["E0001"]),
            Hypothesis(category=RootCauseCategory.MEMORY_EXHAUSTION, explanation="b", score=1.6,
                       supporting_evidence_ids=["E0002"]),
        ],
    )
    g = to_schema(build_graph(diagnosis, events))
    assert g.root_cause_count == 2
    assert {n.id for n in g.nodes if n.kind == "hypothesis"} == {"hyp:db_auth_failure", "hyp:memory_exhaustion"}


def test_contradiction_edges_and_unknown_references() -> None:
    events = [_ev("E0001", "connection refused", 0), _ev("E0002", "ready to accept connections", 5, "db")]
    diagnosis = DiagnosisOutput(
        incident_summary="s", uncertainty_level="medium",
        root_cause_hypotheses=[Hypothesis(category=RootCauseCategory.DB_CONNECTION_REFUSED, explanation="x", score=1,
                                          supporting_evidence_ids=["E0001", "E0404"],
                                          contradictory_evidence_ids=["E0002"])],
        failure_chain=[CausalEdgeClaim(source="E0001", target="E0405", relationship="causes",
                                       evidence_ids=[], origin="inferred")],
    )
    g = to_schema(build_graph(diagnosis, events))
    contra = [e for e in g.edges if e.relationship == "contradicts"]
    assert len(contra) == 1 and contra[0].contradicted and contra[0].source == "ev:E0002"
    assert all("E0404" not in n.id and "E0405" not in n.id for n in g.nodes)  # never invents nodes


def test_graphml_export_roundtrips_and_escapes() -> None:
    events = [_ev("E0001", 'too many clients <script>alert("x")</script> & more', 0)]
    diagnosis = DiagnosisOutput(
        incident_summary="s", uncertainty_level="medium",
        root_cause_hypotheses=[Hypothesis(category=RootCauseCategory.DB_POOL_EXHAUSTION, explanation="x", score=1.5,
                                          supporting_evidence_ids=["E0001"])],
    )
    xml = to_graphml(to_schema(build_graph(diagnosis, events)))
    root = ET.fromstring(xml)  # noqa: S314 - our own output
    ns = {"g": "http://graphml.graphdrawing.org/xmlns"}
    assert len(root.findall(".//g:node", ns)) == 3  # hypothesis, event, service
    assert len(root.findall(".//g:edge", ns)) == 2
    assert "<script>" not in xml and "&lt;script&gt;" in xml


def test_normalized_edges_ignore_service_links() -> None:
    edges = normalized_edges(_sample_graph())
    assert ("ev:E0004", "ev:E0007", "causes") in edges
    assert all(rel != "occurred_in" for _, _, rel in edges)


def test_abstained_diagnosis_has_no_primary_hypothesis() -> None:
    events = [_ev("E0001", "something odd", 0)]
    out = RuleBasedDiagnoser().diagnose(DiagnosisRequest("t", events))
    g = to_schema(build_graph(out, events))
    assert out.abstain and not any(n.primary for n in g.nodes)
