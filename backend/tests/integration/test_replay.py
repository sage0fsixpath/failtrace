"""FailTrace-DTM through the API (rule baseline on the bundled pool-exhaustion sample)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.database.models import HypothesisRevision, PerturbationTrial, ReplayCheckpoint, StabilityEvaluation
from app.database.session import get_sessionmaker
from tests.conftest import register
from tests.integration.test_investigations import _incident_with_sample


def test_replay_runs_and_does_not_replace_the_diagnosis(client: TestClient) -> None:
    h = register(client, "dtm@example.com")
    incident_id = _incident_with_sample(client, h)
    assert client.get(f"/api/v1/incidents/{incident_id}/replay", headers=h).status_code == 404

    resp = client.post(f"/api/v1/incidents/{incident_id}/replay", headers=h)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["state"] == "completed", body["error"]
    r = body["result"]
    assert r["kind"] == "replay" and r["is_baseline"] is True
    steps = r["steps"]
    assert 2 <= len(steps) <= 7
    visible = [s["visible"] for s in steps]
    assert visible == sorted(visible) and visible[-1] == 9  # prefixes only grow; the last sees everything
    assert r["metrics"]["final_diagnosis"] == "db_pool_exhaustion"
    assert r["metrics"]["stable_from"] is not None
    assert any("assumed available when they occurred" in a for a in r["assumptions"])

    with get_sessionmaker()() as db:
        assert db.query(ReplayCheckpoint).count() == len(steps)
        assert db.query(HypothesisRevision).count() == r["metrics"]["revision_count"]

    # A replay is a separate study: the incident still has no diagnosis.
    assert client.get(f"/api/v1/incidents/{incident_id}/investigation", headers=h).status_code == 404
    assert client.get(f"/api/v1/incidents/{incident_id}/replay", headers=h).json()["id"] == body["id"]


def test_stress_test_runs_lightweight_and_extended(client: TestClient) -> None:
    h = register(client, "rcsi@example.com")
    incident_id = _incident_with_sample(client, h)
    resp = client.post(f"/api/v1/incidents/{incident_id}/stress", headers=h)
    assert resp.status_code == 201, resp.text
    r = resp.json()["result"]
    assert resp.json()["state"] == "completed" and r["kind"] == "stress"
    assert r["original"]["label"] == "db_pool_exhaustion"
    assert [t["name"] for t in r["transformations"]] == ["timestamp_shift", "identifier_replacement",
                                                         "irrelevant_warning_injection"]
    assert r["valid_trials"] >= 2 and 0.0 <= r["rcsi"] <= 1.0
    assert all("invariants" in t for t in r["transformations"])

    ext = client.post(f"/api/v1/incidents/{incident_id}/stress?extended=true", headers=h).json()["result"]
    assert len(ext["transformations"]) == 8 and ext["valid_trials"] + len(ext["not_applicable"]) == 8
    with get_sessionmaker()() as db:
        assert db.query(PerturbationTrial).count() == 3 + 8
        assert db.query(StabilityEvaluation).count() == 2
    assert client.get(f"/api/v1/incidents/{incident_id}/stress", headers=h).json()["result"]["seed"] == ext["seed"]


def test_replay_is_workspace_scoped(client: TestClient) -> None:
    owner = register(client, "dtm-owner@example.com")
    incident_id = _incident_with_sample(client, owner)
    other = register(client, "dtm-other@example.com")
    assert client.post(f"/api/v1/incidents/{incident_id}/replay", headers=other).status_code == 404
    assert client.get(f"/api/v1/incidents/{incident_id}/replay", headers=other).status_code == 404
