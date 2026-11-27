"""FailTrace-MED API: plan, request, answer/decline, budget, scoping."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import register
from tests.integration.test_investigations import _incident_with_sample


def test_plan_needs_a_diagnosis_then_tracks_requests_and_budget(client: TestClient) -> None:
    h = register(client, "med@example.com")
    incident_id = _incident_with_sample(client, h)
    assert client.get(f"/api/v1/incidents/{incident_id}/evidence-plan", headers=h).status_code == 409
    client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h)

    plan = client.get(f"/api/v1/incidents/{incident_id}/evidence-plan", headers=h).json()
    assert plan["backend"] == "rule-based-baseline" and plan["budget"] == {"max_requests": 3, "used": 0}
    assert plan["candidates"] and abs(sum(b["belief"] for b in plan["belief"]) - 1.0) < 0.5
    assert any("not a calibrated probability" in x for x in plan["limitations"])
    assert plan["decision"] in ("collect", "stop")

    artifacts = [c["artifact"] for c in plan["candidates"]]
    first = client.post(f"/api/v1/incidents/{incident_id}/evidence-requests", headers=h,
                        json={"artifact": artifacts[0]})
    assert first.status_code == 201, first.text
    assert client.post(f"/api/v1/incidents/{incident_id}/evidence-requests", headers=h,
                       json={"artifact": artifacts[0]}).status_code == 409  # no duplicates
    assert client.post(f"/api/v1/incidents/{incident_id}/evidence-requests", headers=h,
                       json={"artifact": "root_password"}).status_code == 422  # fixed vocabulary only
    rid = first.json()["id"]
    upd = client.patch(f"/api/v1/incidents/{incident_id}/evidence-requests/{rid}", headers=h,
                       json={"status": "declined"})
    assert upd.status_code == 200 and upd.json()["status"] == "declined"

    for a in artifacts[1:3]:
        assert client.post(f"/api/v1/incidents/{incident_id}/evidence-requests", headers=h,
                           json={"artifact": a}).status_code == 201
    after = client.get(f"/api/v1/incidents/{incident_id}/evidence-plan", headers=h).json()
    assert after["budget"]["used"] == 3 and after["decision"] == "stop" and after["recommended"] is None
    assert [r["artifact"] for r in after["history"]] == artifacts[:3]
    assert all(c["artifact"] not in artifacts[:3] for c in after["candidates"])  # asked ones aren't re-offered
    assert client.post(f"/api/v1/incidents/{incident_id}/evidence-requests", headers=h,
                       json={"artifact": artifacts[3]}).status_code == 409  # budget


def test_evidence_plan_is_workspace_scoped(client: TestClient) -> None:
    owner = register(client, "med-owner@example.com")
    incident_id = _incident_with_sample(client, owner)
    client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=owner)
    other = register(client, "med-other@example.com")
    assert client.get(f"/api/v1/incidents/{incident_id}/evidence-plan", headers=other).status_code == 404
