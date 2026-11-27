from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.models import CausalEdge, CausalNode, EvidenceReference, Investigation, RootCauseHypothesis
from app.database.session import get_sessionmaker
from tests.conftest import first_workspace, register

SAMPLE = (Path(__file__).resolve().parents[3] / "datasets" / "samples" / "pool-exhaustion-compose.log").read_bytes()


def _incident_with_sample(client: TestClient, h: dict[str, str]) -> str:
    ws = first_workspace(client, h)
    incident_id = client.post("/api/v1/incidents", headers=h, json={"workspace_id": ws, "title": "503s"}).json()["id"]
    resp = client.post(f"/api/v1/incidents/{incident_id}/files", headers=h,
                       files={"file": ("app.log", SAMPLE, "text/plain")})
    assert resp.status_code == 201
    return incident_id


def test_investigate_end_to_end(client: TestClient) -> None:
    h = register(client, "inv@example.com")
    incident_id = _incident_with_sample(client, h)
    assert client.get(f"/api/v1/incidents/{incident_id}/status", headers=h).json()["state"] is None

    resp = client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["state"] == "completed"
    result = body["result"]
    assert result["is_baseline"] is True and result["backend"] == "rule-based-baseline"
    assert result["diagnosis"]["root_cause_hypotheses"][0]["category"] == "db_pool_exhaustion"
    assert result["verification"]["removed_references"] == []
    assert result["selection"]["total_events"] == 9
    rel = result["reliability"]
    assert rel["model"] == "reliability-rule-based-baseline" and rel["accepted"] is True
    assert rel["probability"] >= rel["threshold"]

    assert client.get(f"/api/v1/incidents/{incident_id}/status", headers=h).json()["state"] == "completed"
    hyps = client.get(f"/api/v1/incidents/{incident_id}/hypotheses", headers=h).json()
    assert hyps[0]["category"] == "db_pool_exhaustion"
    latest = client.get(f"/api/v1/incidents/{incident_id}/investigation", headers=h).json()
    assert latest["id"] == body["id"]

    with get_sessionmaker()() as db:
        rows = db.scalars(select(RootCauseHypothesis).order_by(RootCauseHypothesis.rank)).all()
        assert rows[0].category == "db_pool_exhaustion" and rows[0].verification_status == "reference_valid"
        assert rows[0].is_calibrated is False
        assert db.scalars(select(EvidenceReference)).all()


def test_graph_endpoints_and_persistence(client: TestClient) -> None:
    h = register(client, "graph@example.com")
    incident_id = _incident_with_sample(client, h)
    assert client.get(f"/api/v1/incidents/{incident_id}/graph", headers=h).status_code == 404
    client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h)

    graph = client.get(f"/api/v1/incidents/{incident_id}/graph", headers=h).json()
    ids = {n["id"] for n in graph["nodes"]}
    assert "hyp:db_pool_exhaustion" in ids and "svc:gateway" in ids
    assert graph["is_acyclic"] is True

    gml = client.get(f"/api/v1/incidents/{incident_id}/graph.graphml", headers=h)
    assert gml.status_code == 200
    assert gml.headers["content-type"].startswith("application/graphml+xml")
    assert "attachment" in gml.headers["content-disposition"]
    assert "<graphml" in gml.text

    with get_sessionmaker()() as db:
        nodes = db.scalars(select(CausalNode)).all()
        edges = db.scalars(select(CausalEdge)).all()
        assert {n.node_key for n in nodes} == ids
        assert len(edges) == len(graph["edges"])
        assert {e.origin.value for e in edges if e.relationship_type == "causes"} == {"inferred"}

    other = register(client, "graph-other@example.com")
    assert client.get(f"/api/v1/incidents/{incident_id}/graph", headers=other).status_code == 404
    assert client.get(f"/api/v1/incidents/{incident_id}/graph.graphml", headers=other).status_code == 404

    assert client.delete(f"/api/v1/incidents/{incident_id}", headers=h).status_code == 204
    with get_sessionmaker()() as db:
        assert db.scalars(select(CausalNode)).all() == []


def test_failure_map_before_and_after_diagnosis(client: TestClient) -> None:
    h = register(client, "map@example.com")
    incident_id = _incident_with_sample(client, h)
    before = client.get(f"/api/v1/incidents/{incident_id}/failure-map", headers=h).json()
    assert {n["name"] for n in before["nodes"]} == {"api", "db", "gateway"}
    assert before["diagnosis_given"] is False and all(n["status"] != "root_cause" for n in before["nodes"])

    client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h)
    after = client.get(f"/api/v1/incidents/{incident_id}/failure-map", headers=h).json()
    assert after["root_cause"]["category"] == "db_pool_exhaustion"
    roots = [n for n in after["nodes"] if n["status"] == "root_cause"]
    assert roots and all(n["cited_evidence"] for n in roots)
    assert all(n["explanation"] for n in after["nodes"])
    other = register(client, "map-other@example.com")
    assert client.get(f"/api/v1/incidents/{incident_id}/failure-map", headers=other).status_code == 404


def test_investigate_idempotency(client: TestClient) -> None:
    h = register(client, "idem@example.com")
    incident_id = _incident_with_sample(client, h)
    headers = {**h, "Idempotency-Key": "run-1"}
    first = client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=headers)
    second = client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=headers)
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    with get_sessionmaker()() as db:
        assert len(db.scalars(select(Investigation)).all()) == 1


def test_investigate_requires_evidence(client: TestClient) -> None:
    h = register(client, "empty@example.com")
    ws = first_workspace(client, h)
    incident_id = client.post("/api/v1/incidents", headers=h, json={"workspace_id": ws, "title": "x"}).json()["id"]
    assert client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h).status_code == 409


def test_abstained_investigation(client: TestClient) -> None:
    h = register(client, "abs@example.com")
    ws = first_workspace(client, h)
    incident_id = client.post("/api/v1/incidents", headers=h, json={"workspace_id": ws, "title": "x"}).json()["id"]
    client.post(f"/api/v1/incidents/{incident_id}/files", headers=h,
                files={"file": ("a.log", b"2026-11-25 10:00:00 ERROR api something odd\n", "text/plain")})
    body = client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h).json()
    assert body["state"] == "abstained" and body["abstained"] is True
    assert body["result"]["diagnosis"]["recommended_fixes"] == []


def test_investigation_isolation_and_cascade(client: TestClient) -> None:
    alice = register(client, "alice2@example.com")
    bob = register(client, "bob2@example.com")
    incident_id = _incident_with_sample(client, alice)
    client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=alice)
    for method, path in [("post", "investigate"), ("get", "investigation"), ("get", "status"), ("get", "hypotheses")]:
        assert getattr(client, method)(f"/api/v1/incidents/{incident_id}/{path}", headers=bob).status_code == 404

    assert client.delete(f"/api/v1/incidents/{incident_id}", headers=alice).status_code == 204
    with get_sessionmaker()() as db:
        assert db.scalars(select(Investigation)).all() == []
        assert db.scalars(select(RootCauseHypothesis)).all() == []
