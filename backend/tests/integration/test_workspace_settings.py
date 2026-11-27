from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.calibration.reliability import load_model
from app.database.models import AuditEvent, User, WorkspaceMember, WorkspaceRole
from app.database.session import get_sessionmaker
from tests.conftest import first_workspace, register
from tests.integration.test_investigations import _incident_with_sample


def _add_member(client: TestClient, ws: str, email: str, role: WorkspaceRole) -> dict[str, str]:
    h = register(client, email)
    with get_sessionmaker()() as db:
        user = db.scalar(select(User).where(User.email == email))
        db.add(WorkspaceMember(workspace_id=uuid.UUID(ws), user_id=user.id, role=role))
        db.commit()
    return h


def test_default_target_and_operating_points(client: TestClient) -> None:
    h = register(client, "owner@example.com")
    ws = first_workspace(client, h)
    body = client.get(f"/api/v1/workspaces/{ws}/reliability", headers=h).json()
    assert body["risk_target"] == 0.10 and body["is_default"] is True and body["can_edit"] is True
    assert body["allowed_risk_targets"] == [0.05, 0.10, 0.20, 0.30]
    gate = body["gates"][0]
    assert gate["model"] == "reliability-rule-based-baseline"
    targets = [p["risk_target"] for p in gate["operating_points"]]
    assert targets == [0.05, 0.10, 0.20, 0.30]
    default = next(p for p in gate["operating_points"] if p["risk_target"] == 0.10)
    assert default["threshold"] == load_model("rule-based-baseline").threshold
    assert "not guarantees" in body["note"]


def test_owner_updates_target_and_it_is_audited(client: TestClient) -> None:
    h = register(client, "owner2@example.com")
    ws = first_workspace(client, h)
    resp = client.patch(f"/api/v1/workspaces/{ws}/settings", headers=h, json={"reliability_risk_target": 0.2})
    assert resp.status_code == 200, resp.text
    assert resp.json()["risk_target"] == 0.20 and resp.json()["is_default"] is False
    assert client.get(f"/api/v1/workspaces/{ws}/reliability", headers=h).json()["risk_target"] == 0.20
    with get_sessionmaker()() as db:
        audit = db.scalar(select(AuditEvent).where(AuditEvent.action == "workspace.settings.update"))
        assert audit is not None
        assert audit.details["reliability_risk_target"] == {"from": 0.10, "to": 0.20}


def test_only_presets_are_accepted(client: TestClient) -> None:
    h = register(client, "owner3@example.com")
    ws = first_workspace(client, h)
    for bad in (0.15, 0.0, 1.0, -0.1):
        resp = client.patch(f"/api/v1/workspaces/{ws}/settings", headers=h, json={"reliability_risk_target": bad})
        assert resp.status_code == 422, bad
    resp = client.patch(f"/api/v1/workspaces/{ws}/settings", headers=h,
                        json={"reliability_risk_target": 0.1, "retention_days": 1})
    assert resp.status_code == 422  # unknown settings are rejected, not silently stored


def test_member_and_viewer_cannot_change_settings(client: TestClient) -> None:
    owner = register(client, "owner4@example.com")
    ws = first_workspace(client, owner)
    for email, role in (("member@example.com", WorkspaceRole.MEMBER), ("viewer@example.com", WorkspaceRole.VIEWER)):
        h = _add_member(client, ws, email, role)
        view = client.get(f"/api/v1/workspaces/{ws}/reliability", headers=h)
        assert view.status_code == 200 and view.json()["can_edit"] is False
        resp = client.patch(f"/api/v1/workspaces/{ws}/settings", headers=h, json={"reliability_risk_target": 0.3})
        assert resp.status_code == 403
    admin = _add_member(client, ws, "admin@example.com", WorkspaceRole.ADMIN)
    resp = client.patch(f"/api/v1/workspaces/{ws}/settings", headers=admin, json={"reliability_risk_target": 0.05})
    assert resp.status_code == 200


def test_foreign_workspace_is_not_disclosed(client: TestClient) -> None:
    owner = register(client, "owner5@example.com")
    ws = first_workspace(client, owner)
    stranger = register(client, "stranger@example.com")
    assert client.get(f"/api/v1/workspaces/{ws}/reliability", headers=stranger).status_code == 404
    resp = client.patch(f"/api/v1/workspaces/{ws}/settings", headers=stranger, json={"reliability_risk_target": 0.3})
    assert resp.status_code == 404


def test_investigation_uses_workspace_target(client: TestClient) -> None:
    h = register(client, "target@example.com")
    ws = first_workspace(client, h)
    incident_id = _incident_with_sample(client, h)
    gate = load_model("rule-based-baseline")
    for target in (0.05, 0.30):
        assert client.patch(f"/api/v1/workspaces/{ws}/settings", headers=h,
                            json={"reliability_risk_target": target}).status_code == 200
        result = client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h).json()["result"]
        rel = result["reliability"]
        assert rel["risk_target"] == target
        assert rel["threshold"] == gate.threshold_for(target)
        assert rel["accepted"] is (rel["probability"] >= rel["threshold"])
        assert result["diagnosis"]["abstain"] is (not rel["accepted"])
