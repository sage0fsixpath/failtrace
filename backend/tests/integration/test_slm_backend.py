"""FailTrace-SLM backend through the API, with a fake model server (no GPU needed)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.api import investigations as inv_api
from app.controller.investigation import fail_interrupted
from app.database.models import Investigation, InvestigationState
from app.database.session import get_sessionmaker
from app.inference.registry import BackendUnavailable
from app.inference.slm import SlmDiagnoser, SlmUnavailable
from app.inference.slm_prompt import PROMPT_VERSION
from tests.conftest import register
from tests.integration.test_investigations import _incident_with_sample


class FakeClient:
    """Answers like the real server. ``answer`` gets the user prompt and returns the model text."""

    def __init__(self, answer, prompt_version: str = PROMPT_VERSION) -> None:
        self.answer = answer
        self.prompt_version = prompt_version
        self.prompts: list[str] = []

    def health(self) -> dict:
        return {"status": "ok", "adapter": "failtrace-slm-v0.1", "adapter_sha256": "ab" * 32,
                "revision": "2e1fd397ee46", "prompt_version": self.prompt_version}

    def generate(self, messages: list[dict], max_new_tokens: int = 160) -> dict:
        self.prompts.append(messages[1]["content"])
        return {"text": self.answer(messages[1]["content"]), "new_tokens": 40, "finished": True}


def _cite_pool_errors(prompt: str) -> str:
    """Cite the first two prompt lines that mention the pool, as a trained model would."""
    ids = [ln.split()[0] for ln in prompt.splitlines() if ln.startswith("E") and "QueuePool" in ln][:2]
    return json.dumps({"abstain": False, "causes": [{"category": "db_pool_exhaustion", "evidence": ids}],
                       "alternatives": ["request_timeout"], "missing": []})


@pytest.fixture
def use_slm(monkeypatch):
    def install(answer):
        fake = FakeClient(answer)
        monkeypatch.setattr(inv_api, "get_diagnoser", lambda _settings: SlmDiagnoser(fake))
        return fake
    return install


def test_slm_runs_in_background_and_completes(client: TestClient, use_slm) -> None:
    fake = use_slm(_cite_pool_errors)
    h = register(client, "slm@example.com")
    incident_id = _incident_with_sample(client, h)
    resp = client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h)
    assert resp.status_code == 202 and resp.json()["state"] == "queued"
    # TestClient runs background tasks before returning, so the job has finished now.
    body = client.get(f"/api/v1/incidents/{incident_id}/investigation", headers=h).json()
    assert body["state"] == "completed", body["error"]
    result = body["result"]
    assert result["backend"] == "failtrace-slm" and result["is_baseline"] is False
    assert result["model_version"].startswith("failtrace-slm-v0.1@abab")
    top = result["diagnosis"]["root_cause_hypotheses"][0]
    assert top["category"] == "db_pool_exhaustion" and top["supporting_evidence_ids"]
    assert result["verification"]["hypotheses"][0]["status"] == "reference_valid"
    assert result["diagnosis"]["recommended_fixes"]  # template remediation for the category
    assert "Files: app.log" in fake.prompts[0]  # original filenames, as in training


def test_citations_outside_the_prompt_force_abstention(client: TestClient, use_slm) -> None:
    use_slm(lambda _p: json.dumps({"abstain": False, "causes": [{"category": "dns_resolution_failure",
                                                                 "evidence": ["E9999"]}]}))
    h = register(client, "slm2@example.com")
    incident_id = _incident_with_sample(client, h)
    client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h)
    body = client.get(f"/api/v1/incidents/{incident_id}/investigation", headers=h).json()
    assert body["state"] == "abstained" and body["abstained"] is True
    assert body["result"]["verification"]["forced_abstain"] is True


def test_unusable_model_output_abstains(client: TestClient, use_slm) -> None:
    use_slm(lambda _p: "I think it is the database, probably.")
    h = register(client, "slm3@example.com")
    incident_id = _incident_with_sample(client, h)
    client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h)
    body = client.get(f"/api/v1/incidents/{incident_id}/investigation", headers=h).json()
    assert body["state"] == "abstained"
    assert any("could not be parsed" in x for x in body["result"]["diagnosis"]["limitations"])


def test_server_down_is_503(client: TestClient, monkeypatch) -> None:
    def down(_settings):
        raise BackendUnavailable("FailTrace-SLM server is not reachable")
    monkeypatch.setattr(inv_api, "get_diagnoser", down)
    h = register(client, "slm4@example.com")
    incident_id = _incident_with_sample(client, h)
    resp = client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h)
    assert resp.status_code == 503 and "not reachable" in resp.text


def test_prompt_version_mismatch_is_refused() -> None:
    with pytest.raises(SlmUnavailable, match="prompt format"):
        SlmDiagnoser(FakeClient(_cite_pool_errors, prompt_version="slm-prompt-v0"))


def test_interrupted_investigations_are_failed_on_restart(client: TestClient, use_slm) -> None:
    use_slm(_cite_pool_errors)
    h = register(client, "slm5@example.com")
    incident_id = _incident_with_sample(client, h)
    client.post(f"/api/v1/incidents/{incident_id}/investigate", headers=h)
    with get_sessionmaker()() as db:
        inv = db.query(Investigation).one()
        inv.state = InvestigationState.GENERATING_HYPOTHESES  # simulate a crash mid-run
        db.commit()
        assert fail_interrupted(db) == 1
    body = client.get(f"/api/v1/incidents/{incident_id}/status", headers=h).json()
    assert body["state"] == "failed" and "restarted" in body["error"]


def test_slm_url_must_be_loopback() -> None:
    from app.core.config import Settings

    with pytest.raises(ValueError, match="loopback"):
        Settings(slm_url="http://example.com:8765")
