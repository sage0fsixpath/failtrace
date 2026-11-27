from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

# Configure an isolated SQLite database before the app (and its cached settings) is imported.
_TMP = Path(tempfile.mkdtemp(prefix="failtrace-test-"))
os.environ["FAILTRACE_ENV"] = "test"
os.environ["FAILTRACE_DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["FAILTRACE_JWT_SECRET"] = "test-secret-" + "x" * 40
os.environ["FAILTRACE_MAX_UPLOAD_BYTES"] = "65536"

from fastapi.testclient import TestClient  # noqa: E402

from app.core.rate_limit import auth_limiter, upload_limiter  # noqa: E402
from app.database import models  # noqa: E402,F401
from app.database.base import Base  # noqa: E402
from app.database.session import get_engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_db() -> Iterator[None]:
    engine = get_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    auth_limiter.reset()
    upload_limiter.reset()
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def register(client: TestClient, email: str, password: str = "correct-horse-battery") -> dict[str, str]:
    resp = client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def first_workspace(client: TestClient, headers: dict[str, str]) -> str:
    resp = client.get("/api/v1/workspaces", headers=headers)
    assert resp.status_code == 200
    return resp.json()[0]["id"]
